"""Random walks of one chat's turns through the real store, by the calls that hosts make.

Each walk mixes interrupted, handed back, stopped, expired and settled turns with archives, model
changes and beats, and repeats calls whose answer was lost. At its end the chat has to go on, or say
that it is lost, and no prompt may have been handed to an agent twice. A failure names its seed and
every step of its walk. ``TURN_WALKS=600`` runs more walks than the few of a normal run.
"""

from __future__ import annotations

import itertools
import os
import random
from typing import Any

import pytest
from tests.integration.storage.test_lost_prompt_numbers import _SANDBOX
from tests.integration.storage.test_unadmitted_turn_sandbox import (
    CONTAINER,
    HOST,
    IDLE_TIMEOUT_S,
    _claim,
    _fence,
)
from tests.support.agent_jobs import SHARED_HOST_CAPABILITIES, create_job, expire_attempt
from tests.support.db import due_stop
from tests.support.follow_ups import append_follow_up

from cloud_agent.storage._sql.residency_ends import end_residencies
from cloud_agent_shared.interrupted_runs import (
    MAX_INTERRUPTED_IN_A_ROW,
    RUN_INTERRUPTED,
    RUN_INTERRUPTED_GUIDANCE,
)

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


class Walk:
    def __init__(self, pool: Any, store: Any, rnd: random.Random) -> None:
        self.pool, self.store, self.rnd = pool, store, rnd
        self.log: list[str] = []
        self.prompted: set[str] = set()
        self.job: Any = None
        self.claim: Any = None
        self.box: Any = None
        self.up = False

    async def row(self, sql: str, *args: Any) -> Any:
        async with self.pool.acquire() as conn:
            return await conn.fetchrow(sql, *args)

    async def start(self) -> None:
        await self.store.host_pool.register_host(
            host=HOST,
            credential_hash="test-credential-hash",
            capabilities=SHARED_HOST_CAPABILITIES,
            slots_total=4,
        )
        await self.store.host_pool.record_host_heartbeat(
            host=HOST,
            capabilities=SHARED_HOST_CAPABILITIES,
            sandbox_image_digest="sha256:shared-image",
        )
        self.job = await create_job(self.store, base_sha="a" * 40)
        self.thread, self.user = self.job["thread_id"], self.job["user_id"]

    async def member(self) -> Any:
        return await self.store.sandbox.thread_sandbox(thread_id=self.thread)

    async def beat(self) -> None:
        box = await self.member()
        if box is None or box["container_id"] is None:
            return
        group = {
            "thread_id": self.thread,
            "sandbox_id": box["sandbox_id"],
            "container_id": box["container_id"],
            "sandbox_generation": box["generation"],
        }
        live = self.claim is not None
        for _ in range(2):
            await self.store.sandbox.reconcile_thread_sandbox_observations(
                host=HOST,
                observations=[
                    {
                        **group,
                        "running": self.up,
                        "activity_active": live and self.up,
                        "idle_remaining_seconds": None
                        if live or not self.up
                        else IDLE_TIMEOUT_S - 10,
                        "members": [
                            {
                                "thread_id": self.thread,
                                "activation_generation": box["activation_generation"],
                                "process_generation": 0,
                                "residency_generation": 0,
                                "resident_state": "live" if live and self.up else "restarting",
                            }
                        ],
                    }
                ],
            )
            if self.up and await due_stop(self.store.sandbox)(host=HOST, **group):
                held = await self.member()
                assert held["active_attempt_id"] is None, (
                    "told to stop the container of a running turn"
                )
                self.up = False
                self.log.append("stopped by the beat")
        self.log.append(f"beat up={self.up}")

    async def take(self) -> bool:
        claim = await _claim(self.store)
        if claim is None:
            return False
        assert claim["id"] not in self.prompted, "a prompt is claimed again"
        self.job, self.claim, self.box = claim, claim, None
        self.log.append(f"claim turn {claim['turn_no']}")
        return True

    async def reserve(self) -> None:
        known = await self.member()
        names = (
            {c: known[c] for c in _SANDBOX}
            if known
            else {
                "sandbox_id": "asbx_1",
                "container_name": "sandbox-one",
                "runtime_id": "claude-code",
                "runtime_version": self.claim.get("runtime_version"),
                "sandbox_image_digest": self.claim.get("sandbox_image_digest"),
                "execution_profile": self.job["execution_profile"],
            }
        )
        box = await self.store.sandbox.reserve_thread_sandbox(
            thread_id=self.thread,
            attempt_id=self.claim["attempt_id"],
            lease_generation=self.claim["lease_generation"],
            host=HOST,
            **names,
        )
        assert box is not None, "the sandbox of a claimed turn is refused"
        self.box = box
        self.log.append("reserve")

    async def residency(self) -> bool:
        got = await self.store.residency.establish_residency(
            thread_id=self.thread,
            attempt_id=self.claim["attempt_id"],
            lease_generation=self.claim["lease_generation"],
            host=HOST,
            sandbox_id=self.box["sandbox_id"],
            ttl_seconds=1800,
        )
        self.log.append(f"residency {got is not None}")
        if got is None:
            return False
        self.box = {**self.box, "residency_generation": got["generation"]}
        return True

    async def running(self) -> None:
        self.up = True
        status = "restored" if self.box["native_session_id"] else "new"
        assert await self.store.sandbox.mark_thread_sandbox_running(
            **_fence(self.job, self.claim, self.box), container_id=CONTAINER, context_status=status
        )
        self.log.append("running")

    async def admit(self) -> bool:
        ok = await self.store.sandbox.admit_thread_sandbox_turn(
            **_fence(self.job, self.claim, self.box),
            residency_generation=self.box["residency_generation"],
            job_id=self.job["id"],
        )
        self.log.append(f"admit {ok}")
        return ok

    async def settle(self) -> bool:
        ok = await self.store.sandbox.settle_thread_sandbox(
            **_fence(self.job, self.claim, self.box),
            residency_generation=self.box["residency_generation"],
            job_id=self.job["id"],
            context_status="live",
            native_session_id="native-1",
            idle_timeout_seconds=IDLE_TIMEOUT_S,
            base_sha="a" * 40,
        )
        self.log.append(f"settle {ok is not None}")
        return ok is not None

    async def abandon(self, **how: Any) -> Any:
        left = await self.store.sandbox.abandon_thread_sandbox(
            **_fence(self.job, self.claim, self.box), idle_timeout_seconds=IDLE_TIMEOUT_S, **how
        )
        self.log.append(f"abandon {how} -> {left and left['context_status']}")
        return left

    async def interrupted_in_a_row(self) -> int:
        async with self.pool.acquire() as conn:
            details = await conn.fetch(
                "SELECT detail FROM agent_jobs WHERE thread_id = $1 AND id <> $2 "
                "AND native_turn_no IS NOT NULL ORDER BY turn_no DESC",
                self.thread,
                self.job["id"],
            )
        ended = itertools.takewhile(lambda row: RUN_INTERRUPTED in (row["detail"] or ""), details)
        return len(list(ended))

    async def finish(self, state: str, detail: str | None = None) -> bool:
        asked = await self.row(
            "SELECT cancel_requested FROM agent_jobs WHERE id=$1", self.job["id"]
        )
        if asked["cancel_requested"] and state == "failed":
            state = "cancelled"
        ok = await self.store.attempt_commands.transition(
            job_id=self.job["id"],
            attempt_id=self.claim["attempt_id"],
            lease_generation=self.claim["lease_generation"],
            from_states=("running",),
            to_state=state,
            detail=detail,
        )
        self.log.append(f"finish {state} {ok}")
        if ok:
            self.claim = None
        return ok

    async def expire(self) -> None:
        await expire_attempt(self.pool, self.store, self.claim["attempt_id"])
        actions = await self.store.attempt_commands.reap_expired(max_attempts=3)
        self.log.append(f"reap {[a['action'] for a in actions]}")
        self.claim = None

    async def hand_back(self) -> bool:
        ok = await self.store.attempt_commands.release_claim(
            job_id=self.job["id"],
            attempt_id=self.claim["attempt_id"],
            lease_generation=self.claim["lease_generation"],
            reason="sandbox_manager_unavailable",
        )
        self.log.append(f"hand back {ok}")
        if ok:
            self.claim = None
        return ok

    async def aside(self) -> None:
        """Something that happens beside the turn, whatever its stage."""
        act = self.rnd.choice(
            [
                "none",
                "none",
                "none",
                "stop",
                "archive",
                "beat",
                "end residency",
                "container died",
                "sweep",
                "reap residencies",
            ]
        )
        if act == "none":
            return
        self.log.append(f"[{act}]")
        if act == "stop" and self.claim is not None:
            await self.store.attempt_commands.request_cancel(
                job_id=self.job["id"], user_id=self.user
            )
        elif act == "archive":
            for archived in (True, False):
                try:
                    await self.store.conversation_commands.set_sessions_archived(
                        thread_ids=[self.thread], user_id=self.user, archived=archived
                    )
                except Exception as exc:
                    self.log.append(repr(exc)[:80])
                if self.rnd.random() < 0.5:
                    await self.beat()
        elif act == "beat":
            await self.beat()
        elif act == "end residency":
            async with self.pool.acquire() as conn, conn.transaction():
                await conn.execute(
                    "SELECT 1 FROM agent_thread_sandbox_memberships WHERE thread_id=$1 FOR UPDATE",
                    self.thread,
                )
                ended = await end_residencies(conn, [self.thread])
            for one in ended.stopping:
                await self.store.attempt_commands.request_cancel(job_id=one["job_id"])
        elif act == "container died":
            self.up = False
        elif act == "sweep":
            await self.store.attempt_commands.sweep_queued_follow_ups()
            await self.store.residency.end_due_residencies()
        elif act == "reap residencies" and self.rnd.random() < 0.3:
            async with self.pool.acquire() as conn:
                await conn.execute(
                    "UPDATE agent_thread_sandbox_memberships "
                    "SET residency_lease_expires_at = NOW() - INTERVAL '1 second' "
                    "WHERE residency_status = 'hot'"
                )
            await self.store.residency.reap_expired_residencies()

    async def turn(self) -> None:
        """One claimed attempt, up to a random end."""
        r = self.rnd
        cut = r.random()
        for step in (self.reserve, self.residency, self.running):
            await self.aside()
            if cut < 0.08:
                if r.random() < 0.5:
                    return await self.expire()
                if self.box is not None:
                    await self.abandon(lost=False, detail="x")
                if await self.hand_back():
                    return None
                return None if await self.finish("failed", "x") else await self.expire()
            cut = r.random()
            if await step() is False:
                break
        else:
            await self.aside()
            if r.random() < 0.9 and await self.admit():
                if r.random() < 0.15:  # the answer was lost for good
                    self.log.append("admission unanswered")
                    goes_on = self.box["native_session_id"] is not None
                    given_up = await self.interrupted_in_a_row() >= MAX_INTERRUPTED_IN_A_ROW
                    left = await self.abandon(lost=False, interrupted=goes_on, detail="x")
                    if goes_on and not given_up:
                        assert left is not None, "an intact chat is given up"
                        assert left["context_status"] != "lost", "an intact chat is lost"
                    if not await self.hand_back() and not await self.finish("failed", "x"):
                        await self.expire()
                    return None
                self.prompted.add(self.job["id"])
                return await self.answered()
        if await self.abandon(lost=False, detail="refused") is None and r.random() < 0.3:
            return await self.expire()
        if r.random() < 0.5 and await self.hand_back():
            return None
        if not await self.finish("failed", "refused"):
            await self.expire()
        return None

    async def answered(self) -> None:
        r = self.rnd
        await self.aside()
        end = r.choice(["settle", "settle", "settle", "cut", "cut", "cut", "lost", "killed"])
        session = (
            None if self.box["native_session_id"] else r.choice(["native-1", "native-1", None])
        )
        cut = {
            "lost": True,
            "interrupted": True,
            "native_session_id": session,
            "detail": RUN_INTERRUPTED_GUIDANCE,
        }
        if end == "killed":
            return await self.expire()
        if end == "lost":
            await self.abandon(lost=True, detail="gone")
        elif end == "cut" or not await self.settle():
            await self.abandon(**cut)
            await self.aside()
            if r.random() < 0.3:
                await self.abandon(**cut)
        else:
            if r.random() < 0.2:
                assert await self.settle(), "a repeated settlement is refused"
            await self.aside()
            if r.random() < 0.1:
                await self.abandon(**cut)  # no answer to the settlement was heard
            if r.random() < 0.8:
                if not await self.finish("succeeded"):
                    await self.expire()
                return None
        await self.aside()
        if r.random() < 0.2 or not await self.finish("failed", RUN_INTERRUPTED_GUIDANCE):
            await self.expire()
        return None

    async def check(self) -> None:
        """What has to hold whenever no attempt runs."""
        host = await self.store.host_pool.get_host(host=HOST)
        assert host["slots_used"] == 0, "a place of the host stays taken"
        box = await self.member()
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT id, state, detail, stop_reason, native_turn_no, turn_no FROM agent_jobs "
                "WHERE thread_id=$1 ORDER BY turn_no",
                self.thread,
            )
        for one in rows:
            assert one["state"] != "running", "a turn never ends"
            if one["stop_reason"] and RUN_INTERRUPTED in one["stop_reason"]:
                assert RUN_INTERRUPTED in (one["detail"] or ""), (
                    "an interrupted run does not say so"
                )
        numbers = [o["native_turn_no"] for o in rows if o["native_turn_no"] is not None]
        assert numbers == list(range(1, len(numbers) + 1)), f"numbers {numbers}"
        if box is not None:
            assert box["active_attempt_id"] is None, "an ended attempt holds the chat"

    async def lost(self) -> bool:
        box = await self.member()
        return box is not None and (box["context_status"] == "lost" or box["state"] == "lost")

    async def go(self, turns: int) -> None:
        await self.start()
        for _ in range(turns):
            tries = 0
            while await self.take():
                await self.turn()
                assert self.claim is None
                await self.check()
                tries += 1
                assert tries < 40
            waiting = await self.row(
                "SELECT state FROM agent_jobs WHERE thread_id=$1 AND state='queued'", self.thread
            )
            if waiting is not None:
                await self.beat()
                if await self.take():
                    await self.turn()
                    continue
                raise AssertionError("a queued turn is never claimed")
            if await self.lost():
                self.log.append("chat lost")
                return
            for _ in range(self.rnd.randrange(3)):
                await self.aside()
            if self.rnd.random() < 0.5:
                await self.beat()
            if await self.lost():
                self.log.append("chat lost")
                return
            follow = await append_follow_up(
                self.pool, parent_job_id=self.job["id"], user_id=self.user, prompt="on"
            )
            assert follow is not None
            self.log.append("follow-up")
            if not await self.take():
                await self.beat()
                assert await self.take() or await self.lost(), "the next message is never claimed"
                if await self.lost():
                    return
            await self.turn()
            await self.check()


@pytest.mark.parametrize("seed", range(int(os.environ.get("TURN_WALKS", "24"))))
async def test_a_chat_goes_on_or_says_that_it_is_lost(job_pool, job_store, seed):
    walk = Walk(job_pool, job_store, random.Random(seed))
    try:
        await walk.go(8)
    except Exception as exc:
        raise AssertionError(f"seed {seed}: {exc!r}\n  " + "\n  ".join(walk.log)) from exc
