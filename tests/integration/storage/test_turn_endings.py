"""What each way of ending a turn, or of handing it back, leaves behind.

Several statements in different places end turns. Each test here brings one chat to a known
situation through the calls its owner and its host make, ends the turn with one public call, and
compares the rows and locks (:mod:`tests.support.row_records`) with the record in
``tests/fixtures/turn_endings``. The records say what happens, whether or not it is right: a change
of a statement that ends turns shows its effect as a diff of them.

To write them again after an intended change, with any number of workers::

    WRITE_TURN_ENDINGS=1 make test-db-local ARGS="tests/integration/storage/test_turn_endings.py"

``tests/unit/test_job_state_transitions.py`` lists the statements that write a turn's state. A new
one belongs there, and its ending here.

Three conditions in those statements have no record, because no call leaves what they exclude:

- A finish asks for the lease again as it writes the turn. It locked the attempt and read the same
  lease just before.
- A host's count of used slots does not go below zero. Each claim adds one, only the call that
  closes the claim's attempt takes it away, and an enrolment counts the running attempts.
- Only a message that is ``sending`` is handed over again. Whatever ends the sending also takes the
  turn's name off the message.

Nor can a record show that a claim handed back prefers the reason of a stopped turn to the detail
the turn has: a turn has no detail before it ends.
"""

from __future__ import annotations

import asyncio
import contextlib
import difflib
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio
from tests.integration.storage.test_host_move_out_store import _on_machine, _silent
from tests.support.agent_jobs import create_job, expire_attempt
from tests.support.follow_ups import append_follow_up
from tests.support.row_records import Recorder, recorder
from tests.support.sandbox_deletions import request_delete, worker_fence
from tests.support.sandbox_restores import (
    ARCHIVE_HOST,
    age_restore_failure,
    claim_on_host,
    enable_archives,
    enrol_host,
    receipt,
    reserve,
    sandbox_fence,
)

from cloud_agent.domain.conversation_refusals import TurnNotSettled
from cloud_agent.domain.goals import GoalAction, GoalReportEnvelope
from cloud_agent.domain.projects import ResolvedProjectRepository
from cloud_agent.domain.turn_endings import SettledOutcome
from cloud_agent.schemas.goals import GoalInput
from cloud_agent.storage._sql.residency_ends import STOPPED_TURN_LIMIT_S
from cloud_agent.storage.assembly import Storage
from cloud_agent_shared.interrupted_runs import RUN_INTERRUPTED_GUIDANCE
from cloud_agent_shared.sandbox_restore import (
    CHECKPOINT_INVALID_RELEASE_REASON,
    INVALID_REPORTS_OF_ONE_HOST,
    RESTORE_FAILED_RELEASE_REASON,
    RESTORE_RETRY_DELAYS_S,
)
from cloud_agent_shared.shared_protocol import DISK_FULL_RELEASE_REASON, SANDBOX_MANAGER_UNAVAILABLE

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_RECORDS = Path(__file__).resolve().parents[2] / "fixtures/turn_endings"
_WRITING = bool(os.environ.get("WRITE_TURN_ENDINGS"))
_REWRITE = (
    "WRITE_TURN_ENDINGS=1 make test-db-local "
    f'ARGS="tests/integration/storage/{Path(__file__).name}"'
)

_OWNER = "user-1"
_HOST, _NEXT_HOST = "runner-a", "runner-c"
_CONTAINER = "container-aa"
_SANDBOX = "asbx_restore"
_SESSION = "native-restore"
_IDLE_S, _RETRY_S = 1800, 45
#: The delays that an ending can set: these two, and how long a stopped turn may still run.
_DELAYS_S = {_RETRY_S, int(STOPPED_TURN_LIMIT_S), _IDLE_S}
_FAILED = "the agent failed"
_TIMED_OUT = "shared Agent CLI turn exceeded its execution timeout"
_BUSY = "sandbox_busy"
#: What else a claim is handed back for: the last two mean something to the store, but only while
#: the sandbox is made from its checkpoint.
_REASONS = (
    "claim_failed",
    "control_plane_unavailable",
    "credential_unavailable",
    "fork_in_progress",
    "host_not_online",
    "sandbox_manager_timeout",
    "sandbox_out_of_processes",
    "sandbox_stopped",
    DISK_FULL_RELEASE_REASON,
    SANDBOX_MANAGER_UNAVAILABLE,
    RESTORE_FAILED_RELEASE_REASON,
    CHECKPOINT_INVALID_RELEASE_REASON,
)
_REPORT = GoalReportEnvelope("valid", "complete", "It is shipped.")
_SUCCESS = SettledOutcome("succeeded", "agent completed")

#: How far a turn gets, in order.
_STAGES = ("queued", "claimed", "reserved", "started", "admitted", "settled")


class _Scene:
    """One chat of one owner, and the calls that move it."""

    def __init__(self, pool: Any, watched: Recorder) -> None:
        self.pool = pool
        self.store = Storage(pool)
        self.watched = watched
        self.host = _HOST
        #: The turn that ends, its claim and its sandbox.
        self.turn: dict[str, Any] = {}
        self.claim: dict[str, Any] = {}
        self.sandbox: dict[str, Any] = {}
        #: How often each turn's claim is handed back before it runs.
        self.handed_back = 0
        #: What the host says with a settlement of how the turn ends, if it does.
        self.decided: SettledOutcome | None = None

    @contextlib.asynccontextmanager
    async def ending(self) -> AsyncIterator[None]:
        """Record what the calls inside leave behind."""
        unwatched, self.store = self.store, Storage(self.watched.pool)
        async with self.watched.watching():
            yield
        self.store = unwatched

    # -- the chat's turns -----------------------------------------------------

    async def first_turn(self, stage: str = "queued", **created: Any) -> None:
        """The first turn of a new chat, which is the chat from here on."""
        if not self.turn:
            await enable_archives(self.store)
            await enrol_host(self.store, _HOST, ARCHIVE_HOST)
        self.turn = await create_job(self.store, user_id=_OWNER, **created)
        await self.reach(stage)

    async def first_turn_succeeds(self) -> None:
        await self.first_turn("settled")
        assert await self.finish("succeeded")

    async def later_turn(self, stage: str = "queued") -> None:
        """A message behind a first turn that succeeded."""
        await self.first_turn_succeeds()
        self.turn = await self.message_behind()
        await self.reach(stage)

    async def goal_round(self, stage: str = "queued") -> None:
        """An automatic round of the chat's goal, behind a first turn that succeeded."""
        await self.first_turn_succeeds()
        await self.queue_first_round()
        await self.reach(stage)

    async def queue_first_round(self) -> None:
        goal = await self.set_goal()
        await self.queue_round(goal, wakeup_id=await self.owner_wakeup())

    async def queue_round(self, goal: dict[str, Any], *, wakeup_id: str, late: int = 0) -> None:
        """Queue the round that a wakeup asked for, ``late`` goal writes after it was decided."""
        async with self.store.goal_wakeups.transaction() as conn:
            queued = await self.store.conversation_commands.create_goal_round(
                conn=conn,
                thread_id=self.chat,
                goal_id=goal["goal_id"],
                revision=goal["revision"] - late,
                round_number=1,
                prompt="Go on.",
                client_request_id=f"goal:{self.chat}:1",
                client_request_fingerprint="goal-round:work:1",
                wakeup_id=wakeup_id,
            )
        assert queued is not None
        self.turn = dict(queued)

    async def message_behind(self) -> dict[str, Any]:
        queued = await append_follow_up(
            self.pool, parent_job_id=self.turn["id"], user_id=_OWNER, prompt="and then this"
        )
        assert queued is not None and queued["state"] == "queued"
        return queued

    @property
    def chat(self) -> str:
        return self.turn["thread_id"]

    async def state(self) -> str:
        job = await self.store.conversation_queries.get_job(self.turn["id"])
        assert job is not None
        return job["state"]

    # -- what its host reports ------------------------------------------------

    async def reach(self, stage: str) -> None:
        """Claim the chat's queued turn and run it to ``stage``."""
        for _ in range(self.handed_back if stage != "queued" else 0):
            await self.take()
            assert await self.release(_BUSY, 0)
        steps = (self.take, self.reserve, self.start, self.admit, self.settle)
        for step in steps[: _STAGES.index(stage)]:
            await step()

    async def take(self) -> None:
        claim = await claim_on_host(self.store, self.host, ARCHIVE_HOST)
        assert claim is not None and claim["id"] == self.turn["id"]
        self.claim = claim

    async def reserve(self) -> None:
        self.sandbox = await reserve(self.store, self.turn, self.claim, self.host, _SANDBOX)
        residency = await self.store.residency.establish_residency(
            thread_id=self.chat,
            attempt_id=self.claim["attempt_id"],
            lease_generation=self.claim["lease_generation"],
            host=self.host,
            sandbox_id=_SANDBOX,
            ttl_seconds=1800,
        )
        assert residency is not None
        self.sandbox = {**self.sandbox, "residency_generation": residency["generation"]}

    @property
    def fence(self) -> dict[str, Any]:
        return sandbox_fence(self.turn, self.claim, self.sandbox)

    async def start(self) -> None:
        assert await self.store.sandbox.mark_thread_sandbox_running(
            **self.fence, container_id=_CONTAINER, context_status=self.sandbox["context_status"]
        )

    async def admit(self) -> None:
        assert await self.store.sandbox.admit_thread_sandbox_turn(
            **self.fence,
            residency_generation=self.sandbox["residency_generation"],
            job_id=self.turn["id"],
        )

    async def settle(self, *, prompt_lost: bool = False) -> None:
        assert await self.store.sandbox.settle_thread_sandbox(
            **self.fence,
            residency_generation=self.sandbox["residency_generation"],
            job_id=self.turn["id"],
            context_status="live",
            native_session_id=_SESSION,
            idle_timeout_seconds=_IDLE_S,
            base_sha=self.turn["base_sha"],
            prompt_lost=prompt_lost,
            outcome=self.decided,
        )

    async def container_stops(self) -> None:
        group = await self.store.sandbox.thread_sandbox(thread_id=self.chat)
        assert group is not None
        stopped = await self.store.sandbox.reconcile_thread_sandbox_observation(
            host=self.host,
            sandbox_id=_SANDBOX,
            thread_id=self.chat,
            sandbox_generation=group["generation"],
            container_id=_CONTAINER,
            running=False,
            checkpoint_start_seq=group["start_seq"],
        )
        assert stopped == "stopped"

    async def abandon(self, detail: str, **said: Any) -> None:
        """What the host reports before the finish of a turn that did not settle."""
        assert await self.store.sandbox.abandon_thread_sandbox(
            **self.fence, detail=detail, idle_timeout_seconds=_IDLE_S, **said
        )

    async def finish(self, state: str, detail: str | None = None, **said: Any) -> bool:
        return await self.store.attempt_commands.transition(
            job_id=self.turn["id"],
            attempt_id=self.claim["attempt_id"],
            lease_generation=self.claim["lease_generation"],
            to_state=state,
            detail=detail,
            **said,
        )

    async def release(self, reason: str, retry_after_seconds: float = _RETRY_S) -> bool:
        return await self.store.attempt_commands.release_claim(
            job_id=self.turn["id"],
            attempt_id=self.claim["attempt_id"],
            lease_generation=self.claim["lease_generation"],
            reason=reason,
            retry_after_seconds=retry_after_seconds,
        )

    async def expire(self) -> None:
        await expire_attempt(self.pool, self.store, self.claim["attempt_id"])

    async def turn_ended_alone(self) -> None:
        """The turn ends and its attempt runs on. No call leaves this, since each ends both."""
        async with self.pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_jobs SET state = 'cancelled' WHERE id = $1", self.turn["id"]
            )

    async def reap(self, action: str, *, max_attempts: int = 3) -> None:
        actions = await self.store.attempt_commands.reap_expired(max_attempts=max_attempts)
        assert [taken["action"] for taken in actions] == [action]

    # -- what its owner does --------------------------------------------------

    async def stop(self, state: str = "running") -> None:
        assert (
            await self.store.attempt_commands.request_cancel(job_id=self.turn["id"], user_id=_OWNER)
            == state
        )

    async def set_goal(self, objective: str = "ship it", **changes: Any) -> dict[str, Any]:
        goal = await self.store.goals.set_goal(
            thread_id=self.chat, user_id=_OWNER, goal=GoalInput(objective=objective, **changes)
        )
        assert goal is not None
        return goal

    async def goal(self) -> dict[str, Any]:
        goal = await self.store.goals.get_goal(thread_id=self.chat)
        assert goal is not None
        return goal

    async def owner_wakeup(self) -> str:
        [wakeup] = await self.store.goal_wakeups.claim_wakeups(thread_id=self.chat)
        return wakeup["id"]

    async def send(self, prompt: str) -> dict[str, Any]:
        """A message that waits until the chat's turns have ended."""
        sent = await self.store.pending_messages.submit_message(
            thread_id=self.chat,
            user_id=_OWNER,
            prompt=prompt,
            skill_ids=None,
            attachment_ids=None,
            model=None,
            reasoning_effort=None,
        )
        return sent["message"]

    async def send_into_the_turn(self) -> None:
        """A message its host has, and the agent has not taken yet."""
        message = await self.send("Look here first.")
        queue = self.store.pending_messages
        sending = await queue.begin_send_now(
            thread_id=self.chat,
            user_id=_OWNER,
            message_id=message["id"],
            revision=message["revision"],
        )
        held = await queue.claim_send_now_handoff(
            message_id=message["id"], revision=sending["message"]["revision"], lease_seconds=30
        )
        assert held is not None
        assert await queue.mark_send_now_handoff_accepted(
            message_id=message["id"],
            revision=held["message"]["revision"],
            attempt_id=self.claim["attempt_id"],
        )

    async def others_wait(self) -> None:
        """A turn and a message behind this turn, a message sent into it, and a goal."""
        await self.send_into_the_turn()
        await self.message_behind()
        await self.send("Update the docs.")
        await self.set_goal()
        await self.store.goal_wakeups.release_wakeup(
            wakeup_id=await self.owner_wakeup(), waiting_job_id=self.turn["id"]
        )

    async def message_goes_on(self) -> None:
        """The first waiting message is next, as after no ending that its owner asked for."""
        settled = await self.store.pending_messages.settle_queue(thread_id=self.chat)
        assert settled.head is not None and settled.parent_job_id == self.turn["id"]

    async def archive(self, *others: str) -> None:
        await self.store.conversation_commands.set_sessions_archived(
            thread_ids=[*others, self.chat], user_id=_OWNER, archived=True
        )

    async def access_ends(self) -> None:
        await self.store.owner_work.end_owner_work(_OWNER)

    async def delete_chat(self) -> None:
        await self.store.conversation_commands.delete_sessions(
            thread_ids=[self.chat], user_id=_OWNER
        )

    # -- a chat in its checkpoint ---------------------------------------------

    async def in_checkpoint(self) -> None:
        """A chat whose first turn succeeded, and whose sandbox moves to another host."""
        await self.first_turn_succeeds()
        await self.container_stops()
        group = await self.store.sandbox.thread_sandbox(thread_id=self.chat)
        assert group is not None
        assert await self.store.sandbox.record_sandbox_checkpoint(
            host=_HOST, thread_id=self.chat, checkpoint=receipt(group, self.turn)
        )
        # The only host: nothing else could restore the chat until another enrolls.
        assert await self.store.host_pool.remove_host(host=_HOST, allow_unmoved=True) == "ok"
        await enrol_host(self.store, _NEXT_HOST, ARCHIVE_HOST)
        self.host = _NEXT_HOST

    async def restoring(self, *, reserved: bool = True) -> None:
        """The chat's next turn, whose host makes the sandbox from the checkpoint."""
        await self.in_checkpoint()
        self.turn = await self.message_behind()
        await self.take()
        if reserved:
            self.sandbox = await reserve(self.store, self.turn, self.claim, self.host, _SANDBOX)

    async def sandbox_lost(self) -> None:
        """The sandbox is lost with another chat's turn, which leaves this chat's turns as they are."""
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE agent_sandboxes SET state = 'lost'")

    async def last_restore(self) -> None:
        """Take the queued turn as often as a host may report the checkpoint invalid."""
        for delay in RESTORE_RETRY_DELAYS_S[: INVALID_REPORTS_OF_ONE_HOST - 1]:
            await self.take()
            assert await self.release(CHECKPOINT_INVALID_RELEASE_REASON, 0)
            await age_restore_failure(self.pool, delay)
        await self.take()


type _Ending = Callable[..., Awaitable[None]]

#: Every ending by its name, which is its function's.
_ENDINGS: dict[str, _Ending] = {}


def _ending(function: _Ending) -> _Ending:
    _ENDINGS[function.__name__] = function
    return function


# -- the runner reports the end -----------------------------------------------


@_ending
async def finish_succeeded_settled(scene: _Scene) -> None:
    """The runner reports success after the turn settled, and names another commit than the turn."""
    await scene.later_turn("settled")
    await scene.others_wait()
    async with scene.ending():
        assert await scene.finish("succeeded", "agent completed", base_sha="c0ffee00")


@_ending
async def finish_succeeded_unsettled(scene: _Scene) -> None:
    """The runner reports success of a turn that never settled, which is refused."""
    await scene.later_turn("admitted")
    async with scene.ending():
        with pytest.raises(TurnNotSettled):
            await scene.finish("succeeded", "agent completed")


@_ending
async def finish_failed_settled(scene: _Scene, detail: str = _FAILED) -> None:
    """The runner reports a failure after the turn settled, and could not resume the terminals."""
    await scene.later_turn("settled")
    await scene.others_wait()
    async with scene.ending():
        assert await scene.finish("failed", detail, terminals_left=True)


@_ending
async def finish_failed_unsettled(scene: _Scene) -> None:
    """The runner reports a failure after the prompt was admitted, and says nothing of the chat."""
    await scene.later_turn("admitted")
    await scene.others_wait()
    async with scene.ending():
        assert await scene.finish("failed", _FAILED)


@_ending
async def finish_failed_context_lost(scene: _Scene, detail: str = _FAILED) -> None:
    """The runner gives the chat up after the prompt was admitted, then reports the failure."""
    await scene.later_turn("admitted")
    await scene.others_wait()
    async with scene.ending():
        await scene.abandon(detail, lost=True)
        assert await scene.finish("failed", detail)


@_ending
async def finish_failed_interrupted(scene: _Scene) -> None:
    """The runner keeps the chat of a run that was cut short, then reports the failure."""
    await scene.later_turn("admitted")
    await scene.others_wait()
    async with scene.ending():
        await scene.abandon(RUN_INTERRUPTED_GUIDANCE, lost=True, interrupted=True)
        assert await scene.finish("failed", "the sandbox manager restarted")


@_ending
async def finish_failed_before_prompt(scene: _Scene) -> None:
    """The runner reports a failure before the prompt, with the container running."""
    await scene.later_turn("started")
    await scene.others_wait()
    async with scene.ending():
        assert await scene.finish("failed", "the agent did not start")


@_ending
async def finish_failed_not_begun(scene: _Scene) -> None:
    """The runner gives the sandbox back before the prompt, then reports the failure."""
    await scene.later_turn("started")
    await scene.others_wait()
    async with scene.ending():
        await scene.abandon("the agent did not start", lost=False)
        assert await scene.finish("failed", "the agent did not start")


@_ending
async def finish_failed_before_container(scene: _Scene) -> None:
    """A first turn without a commit fails before its container, and the runner names the commit."""
    await scene.first_turn("reserved", base_sha=None)
    await scene.others_wait()
    async with scene.ending():
        assert await scene.finish("failed", "the image could not be pulled", base_sha="c0ffee00")


@_ending
async def finish_failed_before_sandbox(scene: _Scene) -> None:
    """The control plane refuses a chat's first turn as it is claimed."""
    await scene.first_turn("claimed")
    await scene.others_wait()
    async with scene.ending():
        assert await scene.finish("failed", "the model connection was deleted")


@_ending
async def finish_failed_restoring(scene: _Scene) -> None:
    """The runner reports a failure while the sandbox is made from its checkpoint."""
    await scene.restoring()
    await scene.others_wait()
    async with scene.ending():
        assert await scene.finish("failed", "the source could not be read")


@_ending
async def finish_failed_before_restore(scene: _Scene) -> None:
    """The control plane refuses a turn whose claim would have restored the sandbox."""
    await scene.restoring(reserved=False)
    async with scene.ending():
        assert await scene.finish("failed", "the model connection was deleted")


@_ending
async def finish_failed_sandbox_lost(scene: _Scene) -> None:
    """The control plane refuses a turn whose sandbox is lost, with two turns queued behind it."""
    await scene.later_turn("claimed")
    await scene.others_wait()
    await scene.message_behind()
    await scene.sandbox_lost()
    async with scene.ending():
        assert await scene.finish("failed", "the model connection was deleted")


@_ending
async def finish_failed_container_stopped(scene: _Scene) -> None:
    """The runner reports a failure after the container stopped under the settled turn."""
    await scene.later_turn("settled")
    await scene.container_stops()
    async with scene.ending():
        assert await scene.finish("failed", _FAILED)


@_ending
async def finish_cancelled_settled(scene: _Scene) -> None:
    """The runner reports the owner's Stop after the turn settled."""
    await scene.later_turn("settled")
    await scene.others_wait()
    await scene.stop()
    async with scene.ending():
        assert await scene.finish("cancelled", "cancelled by owner")


@_ending
async def finish_cancelled_unsettled(scene: _Scene) -> None:
    """The runner reports the owner's Stop of an admitted turn that did not settle."""
    await scene.later_turn("admitted")
    await scene.others_wait()
    await scene.stop()
    async with scene.ending():
        assert await scene.finish("cancelled", "cancelled by owner")


@_ending
async def finish_cancelled_context_lost(scene: _Scene) -> None:
    """The runner gives the chat up after the owner's Stop, then reports the Stop."""
    await scene.later_turn("admitted")
    await scene.others_wait()
    await scene.stop()
    async with scene.ending():
        await scene.abandon("cancelled by owner after shared-session admission", lost=True)
        assert await scene.finish("cancelled", "cancelled by owner")


@_ending
async def finish_cancelled_not_begun(scene: _Scene) -> None:
    """The runner gives the sandbox back after a Stop before the prompt, then reports the Stop."""
    await scene.later_turn("started")
    await scene.others_wait()
    await scene.stop()
    async with scene.ending():
        await scene.abandon("cancelled by owner", lost=False)
        assert await scene.finish("cancelled", "cancelled by owner")


@_ending
async def finish_cancelled_access_ended(scene: _Scene) -> None:
    """The runner ends a settled turn that was stopped because its owner's access ended."""
    await scene.later_turn("admitted")
    await scene.access_ends()
    await scene.settle()
    async with scene.ending():
        assert await scene.finish("cancelled", "cancelled by owner")


@_ending
async def finish_cancelled_access_ended_unsettled(scene: _Scene) -> None:
    """The runner ends an admitted, unsettled turn that was stopped as its owner's access ended."""
    await scene.later_turn("admitted")
    await scene.access_ends()
    async with scene.ending():
        assert await scene.finish("cancelled", "cancelled by owner")


@_ending
async def finish_failed_access_ended_context_lost(scene: _Scene) -> None:
    """The runner gives up the chat of a turn stopped as access ended, then reports a failure."""
    await scene.later_turn("admitted")
    await scene.access_ends()
    async with scene.ending():
        await scene.abandon(_FAILED, lost=True)
        assert await scene.finish("failed", _FAILED)


@_ending
async def finish_cancelled_deleted_chat(scene: _Scene) -> None:
    """The runner ends a settled turn that was stopped because its chat was deleted."""
    await scene.later_turn("admitted")
    await scene.delete_chat()
    await scene.settle()
    async with scene.ending():
        assert await scene.finish("cancelled", "cancelled by owner")


@_ending
async def finish_succeeded_round(scene: _Scene) -> None:
    """The runner reports an automatic round that says the goal is complete."""
    await scene.goal_round("settled")
    async with scene.ending():
        assert await scene.finish("succeeded", "agent completed", goal_envelope=_REPORT)


@_ending
async def finish_succeeded_round_of_edited_goal(scene: _Scene) -> None:
    """The runner reports an automatic round whose goal its owner has edited since it began."""
    await scene.goal_round("settled")
    await scene.set_goal(max_rounds=5)
    async with scene.ending():
        assert await scene.finish("succeeded", "agent completed", goal_envelope=_REPORT)


@_ending
async def finish_failed_round_unsettled(scene: _Scene) -> None:
    """The runner reports the failure of an admitted automatic round, with nothing behind it."""
    await scene.goal_round("admitted")
    async with scene.ending():
        assert await scene.finish("failed", _FAILED, goal_envelope=GoalReportEnvelope("absent"))


@_ending
async def finish_after_lease(scene: _Scene) -> None:
    """The runner reports success after its lease expired, which is refused."""
    await scene.later_turn("settled")
    await scene.expire()
    async with scene.ending():
        assert not await scene.finish("succeeded", "agent completed")


# -- the claim is handed back -------------------------------------------------


@_ending
async def release_before_sandbox(scene: _Scene) -> None:
    """The control plane takes back the claim of a chat's first turn."""
    await scene.first_turn("claimed")
    await scene.others_wait()
    async with scene.ending():
        assert await scene.release("credential_unavailable")


@_ending
async def release_reserved(scene: _Scene, reason: str = _BUSY) -> None:
    """A host hands back a turn that reserved its chat's running sandbox, for any claim at once."""
    await scene.later_turn("reserved")
    await scene.others_wait()
    async with scene.ending():
        assert await scene.release(reason, 0)


@_ending
async def release_given_back(scene: _Scene) -> None:
    """A host gives the sandbox back before the prompt, then hands the turn back."""
    await scene.later_turn("started")
    await scene.others_wait()
    async with scene.ending():
        await scene.abandon("the sandbox is busy", lost=False)
        assert await scene.release(_BUSY)


@_ending
async def release_admitted(scene: _Scene) -> None:
    """A host hands back a turn whose prompt was admitted, which is refused."""
    await scene.later_turn("admitted")
    async with scene.ending():
        assert not await scene.release(_BUSY)


@_ending
async def release_stopped(scene: _Scene) -> None:
    """A host hands back a turn that its owner has stopped."""
    await scene.later_turn("reserved")
    await scene.others_wait()
    await scene.stop()
    async with scene.ending():
        assert await scene.release(_BUSY)


@_ending
async def release_stopped_round(scene: _Scene) -> None:
    """A host hands back an automatic round that its owner has stopped."""
    await scene.goal_round("reserved")
    await scene.stop()
    async with scene.ending():
        assert await scene.release(_BUSY)


@_ending
async def release_stopped_round_of_edited_goal(scene: _Scene) -> None:
    """A host hands back a stopped automatic round after its owner edited the goal."""
    await scene.goal_round("reserved")
    await scene.stop()
    await scene.set_goal(max_rounds=5)
    async with scene.ending():
        assert await scene.release(_BUSY)


@_ending
async def release_stopped_sandbox_lost(scene: _Scene) -> None:
    """A stopped turn is handed back after its sandbox was lost, with two turns queued behind it."""
    await scene.later_turn("claimed")
    await scene.others_wait()
    await scene.message_behind()
    await scene.stop()
    await scene.sandbox_lost()
    async with scene.ending():
        assert await scene.release("credential_unavailable")


@_ending
async def release_access_ended(scene: _Scene) -> None:
    """A host hands back a turn that was stopped because its owner's access ended."""
    await scene.later_turn("reserved")
    await scene.access_ends()
    async with scene.ending():
        assert await scene.release(_BUSY)


@_ending
async def release_ended_turn(scene: _Scene) -> None:
    """A host hands back a claim whose turn has already ended."""
    await scene.later_turn("reserved")
    await scene.turn_ended_alone()
    async with scene.ending():
        assert await scene.release(_BUSY)


@_ending
async def release_before_restore(scene: _Scene) -> None:
    """The control plane takes back a claim before the sandbox was asked for."""
    await scene.restoring(reserved=False)
    async with scene.ending():
        assert await scene.release("credential_unavailable")


@_ending
async def release_restoring(scene: _Scene, reason: str = _BUSY) -> None:
    """A host hands back a turn while it makes the sandbox, for a reason of its own."""
    await scene.restoring()
    async with scene.ending():
        assert await scene.release(reason)


@_ending
async def release_restore_failed(scene: _Scene) -> None:
    """A host hands back a turn because the restore failed."""
    await scene.restoring()
    async with scene.ending():
        assert await scene.release(RESTORE_FAILED_RELEASE_REASON)


@_ending
async def release_restore_failed_before_sandbox(scene: _Scene) -> None:
    """A host hands back a turn because the restore failed, before it reserved the sandbox."""
    await scene.restoring(reserved=False)
    async with scene.ending():
        assert await scene.release(RESTORE_FAILED_RELEASE_REASON)


@_ending
async def release_restore_given_back(scene: _Scene) -> None:
    """A host gives back the sandbox it could not restore, then hands the turn back."""
    await scene.restoring()
    async with scene.ending():
        await scene.abandon("the restore failed", lost=False)
        assert await scene.release(RESTORE_FAILED_RELEASE_REASON)


@_ending
async def release_checkpoint_invalid(scene: _Scene) -> None:
    """A host reports the checkpoint invalid for the first time."""
    await scene.restoring()
    async with scene.ending():
        assert await scene.release(CHECKPOINT_INVALID_RELEASE_REASON)


@_ending
async def release_checkpoint_given_up(scene: _Scene) -> None:
    """A host reports the checkpoint invalid for the last time, and the chat is lost."""
    await scene.in_checkpoint()
    scene.turn = await scene.message_behind()
    await scene.last_restore()
    await scene.others_wait()
    async with scene.ending():
        assert await scene.release(CHECKPOINT_INVALID_RELEASE_REASON)


@_ending
async def release_checkpoint_given_up_round(scene: _Scene) -> None:
    """A host reports the checkpoint invalid for the last time, for an automatic round."""
    await scene.in_checkpoint()
    await scene.queue_first_round()
    await scene.last_restore()
    async with scene.ending():
        assert await scene.release(CHECKPOINT_INVALID_RELEASE_REASON)


# -- the lease expires --------------------------------------------------------


@_ending
async def reap_before_sandbox(scene: _Scene) -> None:
    """The lease of a chat's first turn expires before a sandbox was reserved: it runs again."""
    await scene.first_turn("claimed")
    await scene.others_wait()
    await scene.expire()
    async with scene.ending():
        await scene.reap("queued")


@_ending
async def reap_last_attempt(scene: _Scene) -> None:
    """The lease of a turn without a sandbox expires, and it has no attempt left."""
    await scene.first_turn("claimed")
    await scene.others_wait()
    await scene.expire()
    async with scene.ending():
        await scene.reap("failed", max_attempts=1)


@_ending
async def reap_handed_back_before(scene: _Scene) -> None:
    """A turn's lease expires after an earlier claim was handed back, which spent no attempt."""
    scene.handed_back = 1
    await scene.first_turn("claimed")
    await scene.expire()
    async with scene.ending():
        await scene.reap("queued", max_attempts=2)


@_ending
async def reap_last_attempt_sandbox_lost(scene: _Scene) -> None:
    """A turn's last attempt expires after its sandbox was lost, with two turns queued behind it."""
    await scene.later_turn("claimed")
    await scene.others_wait()
    await scene.message_behind()
    await scene.expire()
    await scene.sandbox_lost()
    async with scene.ending():
        await scene.reap("failed", max_attempts=1)


@_ending
async def reap_last_attempt_round_of_replaced_goal(scene: _Scene) -> None:
    """An automatic round's last attempt expires after its owner replaced the goal."""
    await scene.goal_round("claimed")
    await scene.set_goal("write the docs")
    await scene.expire()
    async with scene.ending():
        await scene.reap("failed", max_attempts=1)


@_ending
async def reap_last_attempt_round(scene: _Scene) -> None:
    """The lease of an automatic round without a sandbox expires, and it has no attempt left."""
    await scene.goal_round("claimed")
    await scene.expire()
    async with scene.ending():
        await scene.reap("failed", max_attempts=1)


@_ending
async def reap_stopped(scene: _Scene) -> None:
    """The lease of a stopped turn expires before it reserved a sandbox."""
    await scene.first_turn("claimed")
    await scene.others_wait()
    await scene.stop()
    await scene.expire()
    async with scene.ending():
        await scene.reap("cancelled")


@_ending
async def reap_reserved(scene: _Scene) -> None:
    """The lease expires after the turn reserved its sandbox, before the prompt was admitted."""
    await scene.later_turn("reserved")
    await scene.others_wait()
    await scene.expire()
    async with scene.ending():
        await scene.reap("failed")


@_ending
async def reap_reserved_access_ended(scene: _Scene) -> None:
    """The lease of a turn with a reserved sandbox expires after its owner's access ended."""
    await scene.later_turn("reserved")
    await scene.access_ends()
    await scene.expire()
    async with scene.ending():
        await scene.reap("cancelled")


@_ending
async def reap_admitted(scene: _Scene) -> None:
    """The lease expires after the prompt was admitted."""
    await scene.later_turn("admitted")
    await scene.others_wait()
    await scene.expire()
    async with scene.ending():
        await scene.reap("failed")


@_ending
async def reap_admitted_round(scene: _Scene) -> None:
    """The lease of an admitted automatic round expires, with nothing behind it."""
    await scene.goal_round("admitted")
    await scene.expire()
    async with scene.ending():
        await scene.reap("failed")


@_ending
async def reap_admitted_stopped(scene: _Scene) -> None:
    """The lease of an admitted turn that its owner stopped expires."""
    await scene.later_turn("admitted")
    await scene.others_wait()
    await scene.stop()
    await scene.expire()
    async with scene.ending():
        await scene.reap("cancelled")


@_ending
async def reap_admitted_access_ended(scene: _Scene) -> None:
    """The lease of an admitted turn expires after its owner's access ended."""
    await scene.later_turn("admitted")
    await scene.access_ends()
    await scene.expire()
    async with scene.ending():
        await scene.reap("cancelled")


@_ending
async def reap_settled(scene: _Scene) -> None:
    """The lease expires after the turn settled, before the runner reported its end."""
    await scene.later_turn("settled")
    await scene.others_wait()
    await scene.expire()
    async with scene.ending():
        await scene.reap("failed")


@_ending
async def reap_settled_round(scene: _Scene) -> None:
    """The lease of a settled automatic round expires."""
    await scene.goal_round("settled")
    await scene.expire()
    async with scene.ending():
        await scene.reap("failed")


@_ending
async def reap_settled_stopped(scene: _Scene) -> None:
    """The lease of a settled turn that its owner stopped expires."""
    await scene.later_turn("settled")
    await scene.others_wait()
    await scene.stop()
    await scene.expire()
    async with scene.ending():
        await scene.reap("cancelled")


@_ending
async def reap_decided_success(scene: _Scene) -> None:
    """The lease expires after the turn settled as a success, with a message sent into it."""
    scene.decided = _SUCCESS
    await scene.later_turn("settled")
    await scene.others_wait()
    await scene.expire()
    async with scene.ending():
        await scene.reap("succeeded")


@_ending
async def reap_decided_success_nothing_sent(scene: _Scene) -> None:
    """The lease expires after the turn settled as a success, and a message waits behind it."""
    scene.decided = _SUCCESS
    await scene.later_turn("settled")
    await scene.send("Update the docs.")
    await scene.expire()
    async with scene.ending():
        await scene.reap("succeeded")
    await scene.message_goes_on()


@_ending
async def reap_decided_success_round(scene: _Scene) -> None:
    """The lease of an automatic round expires after it settled as a success."""
    scene.decided = _SUCCESS
    await scene.goal_round("settled")
    await scene.expire()
    async with scene.ending():
        await scene.reap("succeeded")


@_ending
async def reap_decided_success_stopped(scene: _Scene) -> None:
    """The lease of a turn that settled as a success expires after its owner stopped it."""
    scene.decided = _SUCCESS
    await scene.later_turn("settled")
    await scene.others_wait()
    await scene.stop()
    await scene.expire()
    async with scene.ending():
        await scene.reap("cancelled")


@_ending
async def reap_decided_success_refused(scene: _Scene) -> None:
    """The lease expires of a turn whose agent kept no prompt, which cannot be a success."""
    await scene.later_turn("admitted")
    scene.decided = _SUCCESS
    await scene.settle(prompt_lost=True)
    await scene.others_wait()
    await scene.expire()
    async with scene.ending():
        await scene.reap("failed")


@_ending
async def reap_decided_failure(scene: _Scene) -> None:
    """The lease expires after the turn settled as a failure, with a message sent into it."""
    scene.decided = SettledOutcome("failed", _FAILED)
    await scene.later_turn("settled")
    await scene.others_wait()
    await scene.expire()
    async with scene.ending():
        await scene.reap("failed")


@_ending
async def reap_decided_failure_round(scene: _Scene) -> None:
    """The lease of an automatic round expires after it settled as a failure."""
    scene.decided = SettledOutcome("failed", _FAILED)
    await scene.goal_round("settled")
    await scene.expire()
    async with scene.ending():
        await scene.reap("failed")


@_ending
async def reap_settled_access_ended(scene: _Scene) -> None:
    """The lease of a settled turn expires after its owner's access ended."""
    await scene.later_turn("admitted")
    await scene.access_ends()
    await scene.settle()
    await scene.expire()
    async with scene.ending():
        await scene.reap("cancelled")


@_ending
async def reap_interrupted(scene: _Scene) -> None:
    """The lease of a run that was cut short expires, after its runner kept the chat."""
    await scene.later_turn("admitted")
    await scene.abandon(RUN_INTERRUPTED_GUIDANCE, lost=True, interrupted=True)
    await scene.expire()
    async with scene.ending():
        await scene.reap("failed")


@_ending
async def reap_before_restore(scene: _Scene) -> None:
    """The lease expires before the host asked for the sandbox it was to restore."""
    await scene.restoring(reserved=False)
    await scene.expire()
    async with scene.ending():
        await scene.reap("queued")


@_ending
async def reap_restoring(scene: _Scene) -> None:
    """The lease expires while the host makes the sandbox from its checkpoint."""
    await scene.restoring()
    await scene.others_wait()
    await scene.expire()
    async with scene.ending():
        await scene.reap("queued")


@_ending
async def reap_restoring_stopped(scene: _Scene) -> None:
    """The lease of a stopped turn expires while the host makes the sandbox."""
    await scene.restoring()
    await scene.others_wait()
    await scene.stop()
    await scene.expire()
    async with scene.ending():
        await scene.reap("cancelled")


@_ending
async def reap_restoring_last_attempt(scene: _Scene) -> None:
    """The lease expires while the host makes the sandbox, and the turn has no attempt left."""
    await scene.restoring()
    await scene.others_wait()
    await scene.expire()
    async with scene.ending():
        await scene.reap("failed", max_attempts=1)


@_ending
async def reap_ended_turn(scene: _Scene) -> None:
    """The lease of an admitted attempt expires, whose turn has already ended."""
    await scene.later_turn("admitted")
    await scene.turn_ended_alone()
    await scene.expire()
    async with scene.ending():
        await scene.reap("closed_stale")


# -- the owner stops the turn -------------------------------------------------


@_ending
async def stop_queued(scene: _Scene) -> None:
    """The owner stops a queued turn, with a message and a goal behind it."""
    await scene.later_turn()
    await scene.set_goal()
    await scene.send("Update the docs.")
    async with scene.ending():
        await scene.stop("cancelled")


@_ending
async def stop_queued_alone(scene: _Scene) -> None:
    """The owner stops a queued turn with nothing behind it."""
    await scene.later_turn()
    async with scene.ending():
        await scene.stop("cancelled")


@_ending
async def stop_queued_round(scene: _Scene) -> None:
    """The owner stops a queued automatic round, with a message behind it."""
    await scene.goal_round()
    await scene.send("Update the docs.")
    async with scene.ending():
        await scene.stop("cancelled")


@_ending
async def stop_queued_sandbox_lost(scene: _Scene) -> None:
    """The owner stops a queued turn whose sandbox is lost, with two turns queued behind it."""
    await scene.later_turn()
    await scene.message_behind()
    await scene.message_behind()
    await scene.set_goal()
    await scene.sandbox_lost()
    async with scene.ending():
        await scene.stop("cancelled")


@_ending
async def stop_running(scene: _Scene) -> None:
    """The owner stops a running turn, which its runner then ends."""
    await scene.later_turn("admitted")
    await scene.others_wait()
    async with scene.ending():
        await scene.stop()


@_ending
async def stop_running_archived(scene: _Scene) -> None:
    """The owner stops a running turn whose chat is archived, which has paused the queue."""
    await scene.later_turn("admitted")
    await scene.send("Update the docs.")
    await scene.archive()
    async with scene.ending():
        await scene.stop()


@_ending
async def stop_ended(scene: _Scene) -> None:
    """The owner stops a turn that has ended."""
    await scene.first_turn_succeeds()
    async with scene.ending():
        await scene.stop("succeeded")


# -- the owner's access ends, or the chat is deleted --------------------------


@_ending
async def access_ends_queued(scene: _Scene) -> None:
    """The owner's access ends while two turns are queued, with a message and a goal behind them."""
    await scene.later_turn()
    await scene.message_behind()
    await scene.set_goal()
    await scene.send("Update the docs.")
    async with scene.ending():
        await scene.access_ends()


@_ending
async def access_ends_reserved(scene: _Scene) -> None:
    """The owner's access ends before the running turn's prompt was admitted."""
    await scene.later_turn("reserved")
    async with scene.ending():
        await scene.access_ends()


@_ending
async def access_ends_admitted(scene: _Scene) -> None:
    """The owner's access ends after the running turn's prompt was admitted."""
    await scene.later_turn("admitted")
    await scene.others_wait()
    async with scene.ending():
        await scene.access_ends()


@_ending
async def access_ends_stopped(scene: _Scene) -> None:
    """The owner's access ends after the owner stopped the running turn."""
    await scene.later_turn("admitted")
    await scene.stop()
    async with scene.ending():
        await scene.access_ends()


@_ending
async def delete_queued(scene: _Scene) -> None:
    """The owner deletes a chat with two queued turns, and a message and a goal behind them."""
    await scene.later_turn()
    await scene.message_behind()
    await scene.set_goal()
    await scene.send("Update the docs.")
    async with scene.ending():
        await scene.delete_chat()


@_ending
async def delete_reserved(scene: _Scene) -> None:
    """The owner deletes a chat before its running turn's prompt was admitted."""
    await scene.later_turn("reserved")
    async with scene.ending():
        await scene.delete_chat()


@_ending
async def delete_admitted(scene: _Scene) -> None:
    """The owner deletes a chat after its running turn's prompt was admitted."""
    await scene.later_turn("admitted")
    await scene.others_wait()
    async with scene.ending():
        await scene.delete_chat()


async def _in_project(scene: _Scene) -> str:
    """A queued first turn of a project's chat; the project."""
    project = await scene.store.projects.create_named_project(
        user_id=_OWNER,
        name="Checkout",
        repositories=[ResolvedProjectRepository("example-org/example-repo", "example-repo", 0)],
    )
    await scene.first_turn(
        repo=None,
        project_id=project["id"],
        thread_repositories=project["repositories"],
        base_sha=None,
    )
    return project["id"]


@_ending
async def delete_project(scene: _Scene) -> None:
    """The owner deletes a project with its chats, one of which has a queued turn."""
    project_id = await _in_project(scene)
    async with scene.ending():
        await scene.store.projects.delete_named_project(
            user_id=_OWNER, project_id=project_id, conversations_action="delete"
        )


# -- a goal withdraws its queued round ----------------------------------------


@_ending
async def withdraw_cleared(scene: _Scene) -> None:
    """The owner clears the goal while its round is queued and a message waits."""
    await scene.goal_round()
    await scene.send("Update the docs.")
    async with scene.ending():
        assert await scene.store.goals.clear_goal(thread_id=scene.chat, user_id=_OWNER)
    await scene.message_goes_on()


@_ending
async def withdraw_edited(scene: _Scene) -> None:
    """The owner gives the goal another round limit while its round is queued."""
    await scene.goal_round()
    await scene.send("Update the docs.")
    async with scene.ending():
        await scene.set_goal(max_rounds=5)
    await scene.message_goes_on()


@_ending
async def withdraw_paused(scene: _Scene) -> None:
    """The owner pauses the goal while its round is queued."""
    await scene.goal_round()
    await scene.send("Update the docs.")
    goal = await scene.goal()
    async with scene.ending():
        assert await scene.store.goals.pause_goal(
            thread_id=scene.chat, revision=goal["revision"], reason="user"
        )
    await scene.message_goes_on()


@_ending
async def withdraw_decided(scene: _Scene) -> None:
    """The controller decides that the goal is complete while a round is queued."""
    await scene.goal_round()
    await scene.send("Update the docs.")
    goal = await scene.goal()
    async with scene.ending():
        assert await scene.store.goals.apply_action(
            thread_id=scene.chat,
            revision=goal["revision"],
            action=GoalAction("complete", completion_basis="agent_reported"),
            completed_by_job_id=scene.turn["parent_job_id"],
        )
    await scene.message_goes_on()


@_ending
async def withdraw_stale(scene: _Scene) -> None:
    """The sweep withdraws a round that was queued for the goal before its last edit."""
    await scene.first_turn_succeeds()
    await scene.set_goal()
    wakeup_id = await scene.owner_wakeup()
    await scene.queue_round(await scene.set_goal(max_rounds=5), wakeup_id=wakeup_id, late=1)
    await scene.send("Update the docs.")
    async with scene.ending():
        await scene.store.goals.sweep_goal_scheduling(
            arm_after_seconds=60, stalled_after_seconds=600
        )
    await scene.message_goes_on()


@_ending
async def withdraw_with_turn_behind(scene: _Scene) -> None:
    """The owner clears the goal while its round is queued before another turn."""
    await scene.goal_round()
    await scene.message_behind()
    await scene.send("Update the docs.")
    async with scene.ending():
        assert await scene.store.goals.clear_goal(thread_id=scene.chat, user_id=_OWNER)


@_ending
async def withdraw_archived(scene: _Scene) -> None:
    """The owner archives the chat while a round is queued and a message waits."""
    await scene.goal_round()
    await scene.send("Update the docs.")
    async with scene.ending():
        await scene.archive()


@_ending
async def withdraw_archived_two_chats(scene: _Scene) -> None:
    """The owner archives two chats at once, each with a queued round."""
    await scene.first_turn_succeeds()
    first = scene.turn
    await scene.first_turn("claimed")
    assert await scene.finish("failed", "the model connection was deleted")
    await scene.queue_first_round()
    second, scene.turn = scene.chat, first
    await scene.queue_first_round()
    async with scene.ending():
        await scene.archive(second)


# -- the chat's context or sandbox is lost while a turn is queued -------------


@_ending
async def lost_invalid_checkpoint(scene: _Scene) -> None:
    """A host gives up the restore for its running turn, with another turn queued behind."""
    await scene.in_checkpoint()
    scene.turn = await scene.message_behind()
    await scene.last_restore()
    scene.sandbox = await reserve(scene.store, scene.turn, scene.claim, scene.host, _SANDBOX)
    await scene.others_wait()
    async with scene.ending():
        await scene.abandon("the restore failed", lost=False, checkpoint_valid=False)


async def _stopped_with_queued_turn(scene: _Scene) -> None:
    await scene.later_turn()
    await scene.set_goal()
    await scene.send("Update the docs.")
    await scene.container_stops()


@_ending
async def lost_reclaimed_server(scene: _Scene) -> None:
    """The provider took the server that holds the stopped sandbox."""
    await _stopped_with_queued_turn(scene)
    await _on_machine(scene.pool, "ended", observed_state="terminated")
    await _silent(scene.pool)
    async with scene.ending():
        assert await scene.store.compute_resources.lose_reclaimed_groups(
            allocation_id="ended", quiet_seconds=600
        )


@_ending
async def lost_deleted_checkpoint(scene: _Scene) -> None:
    """An administrator deletes a sandbox that is only a checkpoint."""
    await scene.in_checkpoint()
    scene.turn = await scene.message_behind()
    await scene.set_goal()
    async with scene.ending():
        assert await request_delete(scene.store, _SANDBOX, discard=True) == "accepted"


async def _deleting(scene: _Scene, *, discard: bool) -> dict[str, Any]:
    """The fence of the worker that deletes the chat's stopped sandbox."""
    await _stopped_with_queued_turn(scene)
    assert await request_delete(scene.store, _SANDBOX, discard=discard) == "accepted"
    claim = await scene.store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert claim is not None
    return worker_fence(claim)


@_ending
async def lost_discarded_sandbox(scene: _Scene) -> None:
    """The deletion worker has discarded the stopped sandbox."""
    fence = await _deleting(scene, discard=True)
    async with scene.ending():
        assert await scene.store.sandbox.complete_admin_sandbox_discard(**fence)


@_ending
async def lost_archived_sandbox(scene: _Scene) -> None:
    """The deletion worker has removed the stopped sandbox that it archived before."""
    fence = await _deleting(scene, discard=False)
    assert await scene.store.sandbox.record_admin_sandbox_archive(
        **fence, archive_key="s3://archives/one.tar", sha256="a" * 64, size_bytes=4096
    )
    async with scene.ending():
        assert await scene.store.sandbox.complete_admin_sandbox_deletion(**fence)


@_ending
async def lost_found_by_sweep(scene: _Scene) -> None:
    """The sweep finds a queued turn whose chat was lost with another chat's turn."""
    await scene.later_turn()
    await scene.set_goal()
    await scene.sandbox_lost()
    async with scene.ending():
        await scene.store.attempt_commands.sweep_queued_follow_ups()


@_ending
async def lost_found_by_sweep_behind_running(scene: _Scene) -> None:
    """The sweep finds two queued turns behind a running one, in a chat whose context is lost."""
    await scene.later_turn("claimed")
    await scene.message_behind()
    await scene.message_behind()
    # Whatever loses a chat fails its queued turns too, so no call leaves this.
    async with scene.pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_thread_sandbox_memberships "
            "SET native_state = 'lost', context_status = 'lost'"
        )
    async with scene.ending():
        await scene.store.attempt_commands.sweep_queued_follow_ups()


# -- the tests ----------------------------------------------------------------


@pytest_asyncio.fixture(name="scene")
async def _scene(job_pool) -> AsyncIterator[_Scene]:
    async with recorder(job_pool, delays_s=_DELAYS_S) as watched:
        yield _Scene(job_pool, watched)


@contextlib.asynccontextmanager
async def _held(pool: Any, table: str, row_id: Any) -> AsyncIterator[None]:
    """Another writer holds the row meanwhile. A call that waits for it fails after a minute."""
    async with pool.acquire() as conn, conn.transaction(), asyncio.timeout(60):
        await conn.execute(f"SELECT 1 FROM {table} WHERE id = $1 FOR NO KEY UPDATE", row_id)
        yield


@pytest.mark.parametrize("held", ["agent_attempts", "agent_jobs", "agent_threads"])
async def test_an_expired_attempt_that_is_in_use_is_left_to_the_next_pass(
    scene: _Scene, held: str, caplog: pytest.LogCaptureFixture
) -> None:
    await scene.later_turn("claimed")
    await scene.expire()
    rows = {
        "agent_attempts": scene.claim["attempt_id"],
        "agent_jobs": scene.turn["id"],
        "agent_threads": scene.chat,
    }
    async with _held(scene.pool, held, rows[held]):
        assert await scene.store.attempt_commands.reap_expired() == []
    # An error in one attempt is logged, and also leaves it to the next pass.
    assert "agent_attempt_reap_failed" not in caplog.text
    await scene.reap("queued")


async def test_a_lost_chat_that_is_in_use_is_left_to_the_next_sweep(scene: _Scene) -> None:
    await scene.later_turn()
    await scene.sandbox_lost()
    states = []
    async with _held(scene.pool, "agent_threads", scene.chat):
        await scene.store.attempt_commands.sweep_queued_follow_ups()
        states.append(await scene.state())
    await scene.store.attempt_commands.sweep_queued_follow_ups()
    states.append(await scene.state())
    assert states == ["queued", "failed"]


#: The tests that read a record of another test, which may be about to be written.
_unless_writing = pytest.mark.skipif(_WRITING, reason="the records are being written")


def _file(name: str) -> Path:
    return _RECORDS / f"{name.replace('_', '-')}.txt"


async def _record(scene: _Scene, name: str, *said: str) -> str:
    ending = _ENDINGS[name]
    await ending(scene, *said)
    assert ending.__doc__ is not None
    return f"{ending.__doc__}\n\n{scene.watched.text}"


def _compare(name: str, left: str) -> None:
    """Refuse a record that differs from the one in the file."""
    before = _file(name).read_text("utf-8") if _file(name).exists() else ""
    if left != before:
        diff = difflib.unified_diff(
            before.splitlines(), left.splitlines(), "as recorded", "as it is", lineterm="", n=5
        )
        pytest.fail(
            f"{name} leaves something else behind:\n"
            + "\n".join(diff)
            + f"\n\nIf that is intended, write the records again: {_REWRITE}",
            pytrace=False,
        )


@pytest.mark.parametrize("name", _ENDINGS)
async def test_an_ending_leaves_what_is_recorded(scene: _Scene, name: str) -> None:
    left = await _record(scene, name)
    if _WRITING:
        # Put in place whole, since another worker may be reading it.
        written = _file(name).with_suffix(".new")
        written.write_text(left, "utf-8")
        written.replace(_file(name))
    _compare(name, left)


def _reworded(left: str, said: str, instead: str, columns: list[str]) -> str:
    """``left`` with ``instead`` in place of ``said`` in these ``columns``, and nowhere else."""
    lines = left.splitlines(keepends=True)
    saying = [number for number, line in enumerate(lines) if said in line]
    assert [lines[number].strip().split(": ")[0] for number in saying] == columns
    assert instead not in left
    for number in saying:
        lines[number] = lines[number].replace(said, instead)
    return "".join(lines)


@_unless_writing
@pytest.mark.parametrize(
    ("name", "columns"),
    [
        ("finish_failed_settled", ["detail"]),
        ("finish_failed_context_lost", ["detail", "last_error", "last_error"]),
    ],
)
async def test_a_turn_that_took_too_long_ends_like_one_that_failed(
    scene: _Scene, name: str, columns: list[str]
) -> None:
    left = await _record(scene, name, _TIMED_OUT)
    _compare(name, _reworded(left, _TIMED_OUT, _FAILED, columns))


@_unless_writing
@pytest.mark.parametrize("name", ["finish_failed_settled", "finish_failed_unsettled"])
async def test_the_last_attempt_ends_like_the_first(scene: _Scene, name: str) -> None:
    """A turn that ran is not tried again, so a finish does not ask how many attempts are left."""
    scene.handed_back = 2
    left = await _record(scene, name)
    assert "attempt-1" not in left and "attempt-2" not in left
    _compare(name, left.replace("attempt-3", "attempt-1"))


@_unless_writing
@pytest.mark.parametrize("reason", _REASONS)
async def test_a_reason_to_hand_back_a_claim_changes_only_its_name(
    scene: _Scene, reason: str
) -> None:
    left = await _record(scene, "release_reserved", reason)
    _compare(
        "release_reserved", _reworded(left, reason, _BUSY, ["release_reason", "payload", "value"])
    )


@_unless_writing
@pytest.mark.parametrize("reason", _REASONS[:-2])
async def test_a_reason_to_stop_a_restore_changes_only_its_name(scene: _Scene, reason: str) -> None:
    left = await _record(scene, "release_restoring", reason)
    columns = ["release_reason", "payload", "value", "last_error"]
    _compare("release_restoring", _reworded(left, reason, _BUSY, columns))


@_unless_writing
async def test_every_record_has_its_ending() -> None:
    assert {path.name for path in _RECORDS.iterdir()} == {_file(name).name for name in _ENDINGS}
