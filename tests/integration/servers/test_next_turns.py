"""Which turn a chat runs next, at each place that can start one.

A waiting message or an active goal becomes the next turn when a request or a loop looks at the
chat after something changed in it. Each test here brings one chat to a known situation, runs one
such place, and compares what it did with the record in ``tests/fixtures/next_turns``: the turn
that starts, if any, the locks of each transaction in their order, and the rows that say what comes
next (:data:`_TABLES`). A change of the code that decides shows its effect as a diff of them.

How a turn's own end is written is recorded in ``tests/integration/storage/test_turn_endings.py``,
so the transactions that lock an attempt, which only an ending does here, are left out.

To write the records again after an intended change, with any number of workers::

    WRITE_NEXT_TURNS=1 make test-db-local ARGS="tests/integration/servers/test_next_turns.py"

Not here, because no waiting message or goal becomes a turn there: a chat's first turn, a message
that is sent only if the chat is idle, a Fork, and a message on its way into a running turn.
"""

from __future__ import annotations

import contextlib
import difflib
import os
import re
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio
from tests.integration.servers.test_pending_message_queue import (
    api as api,
    limit_queued_turns as limit_queued_turns,
)
from tests.integration.servers.test_pending_message_send_now import (
    _route_input_to,
    _SandboxManager,
    _send_now,
    _steerable,
)
from tests.support.row_records import Recorder, recorder
from tests.support.services import use_services

from cloud_agent.application import send_now as send_now_delivery
from cloud_agent.application.detached_work import finish_detached_work
from cloud_agent.application.goals.controller import run_goal_wakeups
from cloud_agent.application.pending_messages import settle_waiting_queues
from cloud_agent.application.turns.advance import advance
from cloud_agent.domain.turn_endings import SettledOutcome
from cloud_agent.source_control.source_control_runtime import SourceControlUnavailable
from cloud_agent.storage.assembly import Storage
from cloud_agent_shared.shared_protocol import INPUT_TURN_ENDED

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine

    from tests.integration.servers.test_pending_message_queue import Api

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_RECORDS = Path(__file__).resolve().parents[2] / "fixtures/next_turns"
_WRITING = bool(os.environ.get("WRITE_NEXT_TURNS"))
_REWRITE = (
    f'WRITE_NEXT_TURNS=1 make test-db-local ARGS="tests/integration/servers/{Path(__file__).name}"'
)

#: The tables that say what a chat does next.
_TABLES = ("agent_goal_wakeups", "agent_jobs", "agent_pending_messages", "agent_threads")
#: The delays that the watched calls set: a hand-over that is tried again, the wait of a wakeup, an
#: idle sandbox, and how long a stopped turn's process may still run.
_DELAYS_S = {30, 60, 120, 600, 1800}
_OBJECTIVE = {"objective": "the export works"}


class _AppThatCannotLoad:
    """A GitHub App whose credentials this process cannot read just now."""

    def get(self) -> None:
        raise SourceControlUnavailable("github")


class _Scene:
    """One chat of one owner, and the calls that move it."""

    def __init__(self, api: Api, watched: Recorder, limit_queued: Callable[[int], None]) -> None:
        self.api = api
        self.watched = watched
        self.limit_queued = limit_queued
        #: The newest turn, and what its host got with the claim.
        self.job: dict[str, Any] = {}
        self.turn: dict[str, Any] = {}

    @property
    def chat(self) -> str:
        return self.job["thread_id"]

    @contextlib.asynccontextmanager
    async def looking(self) -> AsyncIterator[None]:
        """Record what the calls inside do."""
        unwatched = self.api.store
        self.api.store = Storage(self.watched.pool)
        use_services(self.api.app, storage=self.api.store)
        async with self.watched.watching():
            yield
            await finish_detached_work(30)
        self.api.store = unwatched
        use_services(self.api.app, storage=unwatched)

    # -- the chat's turns -----------------------------------------------------

    async def first_turn(self, **created: Any) -> None:
        """The first turn of a new chat, which runs."""
        self.job = await self.api.create(**created)
        self.turn = await self.api.start(self.job)

    async def idle(self) -> None:
        """A chat whose one turn succeeded."""
        await self.first_turn()
        await self.settle()
        await self.finish("succeeded")

    async def round_runs(self) -> None:
        """A chat whose goal has its first round, which runs."""
        await self.first_turn(goal=_OBJECTIVE)
        await self.settle()
        await self.finish("succeeded")
        await self.newest_runs()

    async def newest_runs(self) -> None:
        self.job = {**(await self.api.turns(self.chat))[-1], "thread_id": self.chat}
        self.turn = await self.api.start(self.job)

    async def settle(self, decided: SettledOutcome | None = None) -> None:
        """The host settles the turn, as its runner does before it sends the end."""
        assert await self.api.store.sandbox.settle_thread_sandbox(
            **self.turn["fence"],
            residency_generation=self.turn["residency_generation"],
            job_id=self.turn["job_id"],
            context_status="live",
            native_session_id=f"native-{self.chat}",
            idle_timeout_seconds=1800,
            base_sha=self.turn["base_sha"],
            outcome=decided,
        )

    async def finish(self, state: str) -> None:
        await self._from_host("finish", {"state": state, "detail": f"ended {state}"}, 200)

    async def finish_is_stored(self) -> None:
        """The first of the commits that a finish makes, and none of the others."""
        # On a connection of its own, as the runner's request is.
        assert await Storage(self.api.pool).attempt_commands.transition(
            job_id=self.turn["job_id"],
            attempt_id=self.turn["attempt_id"],
            lease_generation=self.turn["lease_generation"],
            to_state="succeeded",
        )

    async def report(self, outcome: str) -> None:
        said = f'{{"version":1,"outcome":"{outcome}","reason":"the export"}}'
        text = f"```cloud-agent-goal-report\n{said}\n```"
        event = {"event_type": "message", "payload": {"text": text}, "event_seq": 1}
        await self._from_host("events:batch", {"events": [event]}, 201)

    async def _from_host(self, path: str, body: dict[str, Any], status: int) -> None:
        answer = await self.api.client.post(
            f"/v1/agent/worker/jobs/{self.turn['job_id']}/{path}",
            json=body,
            headers={"Authorization": f"Bearer {self.turn['worker_token']}"},
        )
        assert answer.status_code == status, answer.text

    async def lost(self, action: str) -> None:
        """The runner is not heard of again, and the reaper ends its lease."""
        await self.api.pool.execute(
            "UPDATE agent_attempts SET lease_expires_at = NOW() - INTERVAL '1 second' "
            "WHERE id = $1",
            self.turn["attempt_id"],
        )
        reaped = await self.api.store.attempt_commands.reap_expired()
        assert [taken["action"] for taken in reaped] == [action]

    # -- what its owner does --------------------------------------------------

    async def send(self, prompt: str = "and the docs") -> dict[str, Any]:
        """Send a message, and answer with it if it waits."""
        sent = await self.api.send(self.chat, prompt)
        assert sent.status_code == 201, sent.text
        await finish_detached_work(30)
        return sent.json()["pending"]

    async def hold(self, message: dict[str, Any]) -> dict[str, Any]:
        held = await self.api.edit(self.chat, message, state="held")
        assert held.status_code == 200, held.text
        await finish_detached_work(30)
        return held.json()["pending"]

    async def stop(self) -> None:
        stopped = await self.api.client.post(f"/v1/agent/jobs/{self.job['id']}/cancel")
        assert stopped.status_code == 200, stopped.text
        await finish_detached_work(30)

    async def goal(self, method: str, path: str = "", **body: Any) -> None:
        written = await self.api.client.request(
            method, f"/v1/agent/threads/{self.chat}/goal{path}", json=body or None
        )
        assert written.status_code == 200, written.text

    async def advance(self) -> None:
        await advance(
            self.api.store,
            thread_id=self.chat,
            owners=self.api.owners,
            github_app=None,
            wait_for_goal=True,
        )

    # -- the loops ------------------------------------------------------------

    async def queue_pass(self, github_app: Any = None) -> None:
        await settle_waiting_queues(self.api.store, owners=self.api.owners, github_app=github_app)

    async def wakeup_pass(self) -> None:
        await run_goal_wakeups(store=self.api.store, owners=self.api.owners)

    async def goal_pass(self) -> None:
        await self.api.store.goals.sweep_goal_scheduling(
            arm_after_seconds=60, stalled_after_seconds=3600
        )


type _Place = Callable[[_Scene], Awaitable[None]]

_PLACES: dict[str, _Place] = {}


def _place(watched: _Place) -> _Place:
    _PLACES[watched.__name__] = watched
    return watched


# -- the owner's requests ------------------------------------------------------


@_place
async def send_to_an_idle_chat(scene: _Scene) -> None:
    """The owner sends a message to a chat in which nothing runs."""
    await scene.idle()
    async with scene.looking():
        await scene.send()


@_place
async def send_behind_a_running_turn(scene: _Scene) -> None:
    """The owner sends a message while a turn runs."""
    await scene.first_turn()
    async with scene.looking():
        await scene.send()


@_place
async def continue_a_stopped_queue(scene: _Scene) -> None:
    """The owner continues a queue that the end of a stopped turn paused."""
    await scene.first_turn()
    await scene.send()
    await scene.stop()
    await scene.settle()
    await scene.finish("cancelled")
    async with scene.looking():
        assert (await scene.api.resume(scene.chat)).status_code == 200


@_place
async def let_a_held_message_go(scene: _Scene) -> None:
    """The owner saves the message whose edit held the line, in a chat in which nothing runs."""
    await scene.first_turn()
    held = await scene.hold(await scene.send())
    await scene.settle()
    await scene.finish("succeeded")
    async with scene.looking():
        saved = await scene.api.edit(scene.chat, held, prompt="and all the docs", state="queued")
        assert saved.status_code == 200, saved.text


@_place
async def delete_the_message_that_held_the_line(scene: _Scene) -> None:
    """The owner deletes a held message, with another behind it and nothing running."""
    await scene.first_turn()
    held = await scene.hold(await scene.send())
    await scene.send("then the changelog")
    await scene.settle()
    await scene.finish("succeeded")
    async with scene.looking():
        assert (await scene.api.delete(scene.chat, held)).status_code == 200


@_place
async def send_now_in_an_idle_chat(scene: _Scene) -> None:
    """The owner sends a waiting message now, after the turn it waited for was stopped."""
    await scene.first_turn()
    waiting = await scene.send()
    await scene.stop()
    await scene.settle()
    await scene.finish("cancelled")
    async with scene.looking():
        assert (await _send_now(scene.api, scene.chat, waiting)).status_code == 200


@_place
async def send_now_into_a_turn_that_ends(scene: _Scene) -> None:
    """The host refuses a message because the turn has ended, before anything looks at the chat."""
    await _message_into_a_turn_that_ends(scene, scene.looking())


async def _message_into_a_turn_that_ends(
    scene: _Scene, around: contextlib.AbstractAsyncContextManager[None]
) -> None:
    await _steerable(scene.api)
    await scene.first_turn()
    waiting = await scene.send()
    await scene.settle()
    host = _SandboxManager(
        {"accepted": False, "reason": INPUT_TURN_ENDED}, during=scene.finish_is_stored
    )
    with pytest.MonkeyPatch.context() as patch:
        _route_input_to(patch, host)
        # The request looks for later messages beside its own last read, on a second connection.
        # Here that begins once the request has its answer, so that one connection does both.
        later: list[Coroutine[Any, Any, None]] = []
        patch.setattr(send_now_delivery, "start_send_now_handover", later.append)
        async with around:
            assert (await _send_now(scene.api, scene.chat, waiting)).status_code == 200
            [look_for_later_messages] = later
            await look_for_later_messages


@_place
async def stop_a_queued_turn(scene: _Scene) -> None:
    """The owner stops a turn that no host has yet, with a message behind it."""
    await scene.idle()
    await scene.send()
    scene.job = {**(await scene.api.turns(scene.chat))[-1], "thread_id": scene.chat}
    await scene.send("then the changelog")
    async with scene.looking():
        await scene.stop()


@_place
async def set_a_goal(scene: _Scene) -> None:
    """The owner sets a goal in a chat in which nothing runs."""
    await scene.idle()
    async with scene.looking():
        await scene.goal("PUT", goal=_OBJECTIVE)


@_place
async def resume_a_goal(scene: _Scene) -> None:
    """The owner resumes a paused goal in a chat in which nothing runs."""
    await scene.idle()
    await scene.goal("PUT", goal=_OBJECTIVE)
    await scene.goal("POST", "/pause")
    async with scene.looking():
        await scene.goal("POST", "/resume")


@_place
async def set_a_goal_behind_a_running_turn(scene: _Scene) -> None:
    """The owner sets a goal while a turn runs."""
    await scene.first_turn()
    async with scene.looking():
        await scene.goal("PUT", goal=_OBJECTIVE)


@_place
async def pause_a_goal_with_a_message_waiting(scene: _Scene) -> None:
    """The owner pauses a goal whose queued round a message waits behind."""
    await scene.idle()
    await scene.goal("PUT", goal=_OBJECTIVE)
    await scene.send()
    async with scene.looking():
        await scene.goal("POST", "/pause")


# -- the end of a turn, as its runner reports it -------------------------------


@_place
async def finish_with_nothing_next(scene: _Scene) -> None:
    """A turn succeeds in a chat with no message and no goal."""
    await scene.first_turn()
    await scene.settle()
    async with scene.looking():
        await scene.finish("succeeded")


@_place
async def finish_with_a_message_waiting(scene: _Scene) -> None:
    """A turn succeeds with two messages behind it."""
    await scene.first_turn()
    await scene.send()
    await scene.send("then the changelog")
    await scene.settle()
    async with scene.looking():
        await scene.finish("succeeded")


@_place
async def finish_failed_with_a_message_waiting(scene: _Scene) -> None:
    """A turn fails with a message behind it."""
    await scene.first_turn()
    await scene.send()
    await scene.settle()
    async with scene.looking():
        await scene.finish("failed")


@_place
async def finish_the_turn_that_set_the_goal(scene: _Scene) -> None:
    """The first turn of a chat with a goal succeeds."""
    await scene.first_turn(goal=_OBJECTIVE)
    await scene.settle()
    async with scene.looking():
        await scene.finish("succeeded")


@_place
async def finish_a_round(scene: _Scene) -> None:
    """A round of the goal succeeds and does not say that the goal is reached."""
    await scene.round_runs()
    await scene.settle()
    async with scene.looking():
        await scene.finish("succeeded")


@_place
async def finish_a_round_with_a_message_waiting(scene: _Scene) -> None:
    """A round of the goal succeeds with a message of the owner behind it."""
    await scene.round_runs()
    await scene.send()
    await scene.settle()
    async with scene.looking():
        await scene.finish("succeeded")


@_place
async def finish_the_message_before_a_goal(scene: _Scene) -> None:
    """The owner's message, which went before the goal's next round, succeeds as a turn."""
    await scene.round_runs()
    await scene.send()
    await scene.settle()
    await scene.finish("succeeded")
    await scene.newest_runs()
    await scene.settle()
    async with scene.looking():
        await scene.finish("succeeded")


@_place
async def finish_a_round_that_reached_the_goal(scene: _Scene) -> None:
    """A round of the goal succeeds and reports that the goal is reached."""
    await scene.round_runs()
    await scene.report("complete")
    await scene.settle()
    async with scene.looking():
        await scene.finish("succeeded")


@_place
async def finish_a_stopped_round_with_a_message_sent_since(scene: _Scene) -> None:
    """A round that the owner stopped ends, and they have sent a message after the Stop."""
    await scene.round_runs()
    await scene.stop()
    await scene.send()
    await scene.settle()
    async with scene.looking():
        await scene.finish("cancelled")


@_place
async def finish_while_the_app_cannot_be_loaded(scene: _Scene) -> None:
    """A round succeeds with a message behind it, and the GitHub App cannot be loaded."""
    await scene.round_runs()
    await scene.send()
    await scene.settle()
    services = scene.api.app.state.services
    use_services(scene.api.app, source_control=SimpleNamespace(github=_AppThatCannotLoad()))
    async with scene.looking():
        await scene.finish("succeeded")
    use_services(scene.api.app, source_control=services.source_control)


@_place
async def finish_with_the_owner_at_the_limit(scene: _Scene) -> None:
    """A round succeeds with a message behind it, and its owner may have no more turns queued."""
    await scene.round_runs()
    await scene.send()
    await scene.settle()
    await scene.api.create(prompt="takes the place")
    scene.limit_queued(1)
    async with scene.looking():
        await scene.finish("succeeded")


# -- the loops ------------------------------------------------------------------


@_place
async def queue_pass_after_a_lost_finish(scene: _Scene) -> None:
    """The loop finds a message behind a turn that the reaper ended as its host had decided."""
    await scene.first_turn()
    await scene.send()
    await scene.settle(SettledOutcome("succeeded", "agent completed"))
    await scene.lost("succeeded")
    async with scene.looking():
        await scene.queue_pass()


@_place
async def queue_pass_after_a_lost_runner(scene: _Scene) -> None:
    """The loop finds a message behind a turn that the reaper failed."""
    await scene.first_turn()
    await scene.send()
    await scene.lost("failed")
    async with scene.looking():
        await scene.queue_pass()


@_place
async def queue_pass_after_a_paused_goal(scene: _Scene) -> None:
    """The loop finds a message behind a round that a pause of the goal withdrew."""
    await scene.idle()
    await scene.goal("PUT", goal=_OBJECTIVE)
    await scene.send()
    await scene.goal("POST", "/pause")
    async with scene.looking():
        await scene.queue_pass()


@_place
async def queue_pass_after_a_message_into_a_turn_that_ended(scene: _Scene) -> None:
    """The loop finds a message that was on its way into a turn when that turn ended."""
    await _message_into_a_turn_that_ends(scene, contextlib.nullcontext())
    async with scene.looking():
        await scene.queue_pass()


@_place
async def queue_pass_while_the_app_cannot_be_loaded(scene: _Scene) -> None:
    """The loop finds a message behind a lost finish, and the GitHub App cannot be loaded."""
    await scene.first_turn()
    await scene.send()
    await scene.settle(SettledOutcome("succeeded", "agent completed"))
    await scene.lost("succeeded")
    async with scene.looking():
        await scene.queue_pass(_AppThatCannotLoad())


async def _round_that_finished_unheard(scene: _Scene, *, message: bool = False) -> None:
    """A round's finish is stored, and the process stops before it looks at what comes next."""
    await scene.round_runs()
    if message:
        await scene.send()
    await scene.settle()
    await scene.finish_is_stored()


@_place
async def wakeup_pass_after_a_round(scene: _Scene) -> None:
    """The loop finds the wakeup of a round after whose finish the process stopped."""
    await _round_that_finished_unheard(scene)
    async with scene.looking():
        await scene.wakeup_pass()


@_place
async def wakeup_pass_with_a_message_waiting(scene: _Scene) -> None:
    """The loop finds the wakeup of such a round, and a message of the owner waits."""
    await _round_that_finished_unheard(scene, message=True)
    async with scene.looking():
        await scene.wakeup_pass()


@_place
async def goal_pass_after_a_lost_wakeup(scene: _Scene) -> None:
    """An active goal has no wakeup and nothing runs: one loop makes it, and the next takes it."""
    await _round_that_finished_unheard(scene)
    await scene.api.pool.execute("DELETE FROM agent_goal_wakeups WHERE state = 'pending'")
    async with scene.looking():
        await scene.goal_pass()
        await scene.wakeup_pass()


# -- the tests ----------------------------------------------------------------


@pytest_asyncio.fixture(name="scene")
async def _scene(api: Api, limit_queued_turns: Callable[[int], None]) -> AsyncIterator[_Scene]:
    async with recorder(api.pool, delays_s=_DELAYS_S) as watched:
        yield _Scene(api, watched, limit_queued_turns)


def _file(name: str) -> Path:
    return _RECORDS / f"{name.replace('_', '-')}.txt"


def _what_comes_next(record: str) -> str:
    """The part of a record that says what the chat does next."""
    locks, _, rows = record.partition("\n\n")
    transactions = [
        found
        for found in re.split(r"^locks.*\n", locks, flags=re.MULTILINE)
        if found.strip() and "agent_attempts " not in found
    ]
    told = [
        entry.rstrip()
        for entry in re.split(r"\n(?=\S)", rows.removeprefix("rows\n"))
        if entry.startswith(_TABLES)
    ]
    # Its words are not what is recorded here.
    told = [re.sub(r'("<goal_round [^>]*>).*"$', r'\1 ..."', row, flags=re.M) for row in told]
    # A turn that starts is the only one that is inserted here.
    started = re.findall(r"^agent_jobs (\S+): inserted$", rows, flags=re.MULTILINE)
    return "\n\n".join(
        [
            f"starts {', '.join(started) or 'nothing'}",
            *(f"locks, in order\n{found.rstrip()}" for found in transactions),
            "\n".join(["rows", *told]) if told else "writes nothing",
        ]
    )


@pytest.mark.parametrize("name", _PLACES)
async def test_a_place_starts_what_is_recorded(scene: _Scene, name: str) -> None:
    await _PLACES[name](scene)
    said = _PLACES[name].__doc__
    assert said is not None
    found = f"{said}\n\n{_what_comes_next(scene.watched.text)}\n"
    if _WRITING:
        # Put in place whole, since another worker may be reading it.
        written = _file(name).with_suffix(".new")
        written.write_text(found, "utf-8")
        written.replace(_file(name))
    recorded = _file(name).read_text("utf-8") if _file(name).exists() else ""
    if found != recorded:
        diff = difflib.unified_diff(
            recorded.splitlines(), found.splitlines(), "as recorded", "as it is", lineterm="", n=5
        )
        pytest.fail(
            f"{name} does something else:\n"
            + "\n".join(diff)
            + f"\n\nIf that is intended, write the records again: {_REWRITE}",
            pytrace=False,
        )


@pytest.mark.skipif(_WRITING, reason="the records are being written")
async def test_every_record_has_its_place() -> None:
    assert {path.name for path in _RECORDS.iterdir()} == {_file(name).name for name in _PLACES}
