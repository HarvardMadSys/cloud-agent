"""A node move whose old server ends before the replacement was verified.

The provider ends the server, SSH to it stops answering, and only then is its end observed.
What the replacement holds at that moment decides whether it is released, kept for an
administrator, or started.
"""

from __future__ import annotations

import inspect
import json
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import asyncpg
import pytest
from pydantic import SecretStr
from tests.support.compute_rotation import (
    heartbeats,
    ready_slot,
    rig,
    rotation_of,
    run_all,
    successor_of,
)

from cloud_agent.application.compute import compute_rotation, compute_steps
from cloud_agent.domain.compute import public_operation
from cloud_agent.domain.host_pool import hash_secret
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.ports.external.compute_provider import ProviderError, ProviderReceipt
from cloud_agent.providers.compute.compute_secrets import ComputeSecretError
from cloud_agent.schemas.compute import (
    ExtendComputeRequest,
    RetireComputeRequest,
    RotateComputeRequest,
)
from cloud_agent.storage._sql.compute_admission import host_compute_admission

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


class Move:
    """A queued move of a serving Host, whose old server a test can end at any point."""

    def __init__(self, r, db, source, host) -> None:
        self.r, self.db, self.source, self.host = r, db, source, host
        self.dead = False
        self.alerts: list[tuple[str, str]] = []
        self.effects: list[str] = []

    @classmethod
    async def queue(cls, db, store, hosts, monkeypatch) -> Move:
        r = await rig(store, hosts, monkeypatch)
        source, host = await ready_slot(r, db)
        move = cls(r, db, source, host)
        for name in ("deploy", "stop", "transfer", "wipe", "revoke_transfer"):
            monkeypatch.setattr(r.nodes, name, move._unreachable_once_dead(name))

        async def deliver(event, details):
            move.alerts.append((event, details["reason"]))
            move.effects.append(details.get("effect", ""))

        monkeypatch.setattr(compute_steps, "deliver_event", deliver)
        # A restart over a lost connection is given up at once.
        monkeypatch.setattr(compute_rotation, "_VERIFY_TIMEOUT", timedelta(0))
        monkeypatch.setattr(compute_rotation, "_RESTART_TIMEOUT", timedelta(0))
        await r.commands.rotate(
            r.allocation_id,
            RotateComputeRequest(request_id="move-now", expected_revision=source["revision"]),
            actor="admin",
        )
        return move

    def _unreachable_once_dead(self, name):
        original = getattr(self.r.nodes, name)

        async def call(node, *args, **kwargs):
            if self.dead and node is not None and node.display_name == "first-node":
                raise ProviderError("ssh_connection_failed", "SSH verification failed")
            return await original(node, *args, **kwargs)

        return call

    async def step(self) -> bool:
        """Run one due operation; when none is due, let every wait elapse."""
        operation = await self.r.repo.claim_operation(worker_id="rotation-test")
        if operation is None:
            async with self.db.acquire() as conn:
                await conn.execute(
                    "UPDATE agent_compute_operations SET next_attempt_at=NOW() WHERE state='waiting'"
                )
            if not self.dead:
                await heartbeats(self.db)
            return False
        await self.r.worker.execute_claimed(operation)
        return True

    async def until(self, reached) -> None:
        for _ in range(60):
            if await reached():
                return
            await self.step()
        raise AssertionError("the move never got there")

    async def rotation(self) -> dict:
        return await rotation_of(self.r, self.r.allocation_id)

    async def staged(self) -> bool:
        return await self.acquire_state() == "succeeded"

    async def acquire_state(self) -> str | None:
        candidates = await successor_of(self.db, self.r.allocation_id)
        if not candidates:
            return None
        operations = await self.r.repo.list_operations(
            allocation_id=candidates[0]["id"], kinds=["acquire"]
        )
        return operations[0]["state"]

    async def end_source(self, *, observed: bool = True) -> None:
        self.dead = True
        async with self.db.acquire() as conn:
            await conn.execute(
                "UPDATE agent_runner_hosts SET last_heartbeat_at=NOW()-INTERVAL '1 hour' "
                "WHERE host=$1",
                self.host,
            )
        if observed:
            await self.observe_end()

    async def observe_end(self) -> None:
        """Save what an inspection of the ended server saves."""
        await self.r.repo.observe_allocation(
            allocation_id=self.r.allocation_id,
            observation={
                "external_id": self.source["external_id"],
                "observed_state": "terminated",
                "provider_state": "expired_not_found",
                "scope_complete": True,
            },
        )

    async def settle(self) -> dict:
        await run_all(self.r, self.db)
        return await rotation_of(self.r, self.r.allocation_id)

    async def candidate(self) -> dict:
        [candidate] = await successor_of(self.db, self.r.allocation_id)
        return candidate

    async def serving_server(self) -> str:
        async with self.db.acquire() as conn:
            return await conn.fetchval(
                """SELECT n.allocation_id FROM agent_runner_hosts h
                JOIN agent_compute_nodes n ON n.id=h.compute_node_id WHERE h.host=$1""",
                self.host,
            )

    async def remove_source(self) -> None:
        row = await self.r.repo.get_allocation(self.r.allocation_id)
        await self.r.repo.remove_allocation(
            allocation_id=row["id"], expected_revision=row["revision"]
        )

    async def cancel_acknowledged(self, rotation, reason: str) -> None:
        assert public_operation(rotation)["cancel_acknowledgement"] == reason
        await self.r.repo.cancel_operation(rotation["id"], acknowledged_reason=reason)

    async def set_server(self, allocation_id: str, assignments: str) -> None:
        async with self.db.acquire() as conn:
            await conn.execute(
                f"UPDATE agent_compute_allocations SET {assignments} WHERE id=$1",
                allocation_id,
            )

    def reason(self, rotation) -> str:
        return rotation["result"]["blocked_reasons"][0]["code"]


class StorageFaults:
    """Fail one call of the repository: the ``number``-th while a run is watched."""

    def __init__(self, repo, monkeypatch) -> None:
        self.number = self.calls = 0
        self.committed = self.failed = False
        for name in dir(type(repo)):
            if not name.startswith("_") and inspect.iscoroutinefunction(getattr(repo, name)):
                monkeypatch.setattr(repo, name, self._watched(getattr(repo, name)))

    @contextmanager
    def at(self, number: int, *, committed: bool):
        self.number, self.committed, self.calls, self.failed = number, committed, 0, False
        yield
        self.number = 0

    def _watched(self, original):
        async def call(*args, **kwargs):
            self.calls += 1
            fails = self.calls == self.number
            if fails and not self.committed:
                self.failed = True
                raise asyncpg.DeadlockDetectedError("deadlock detected")
            answer = await original(*args, **kwargs)
            if fails:
                self.failed = True
                raise asyncpg.ConnectionDoesNotExistError("connection was closed")
            return answer

        return call


@pytest.fixture
async def move(host_pool_db, host_pool_store, hosts, monkeypatch) -> Move:
    return await Move.queue(host_pool_db, host_pool_store, hosts, monkeypatch)


async def test_a_replacement_without_a_copy_is_released_and_no_other_type_is_leased(move):
    async def acquiring() -> bool:
        return await move.acquire_state() is not None

    await move.until(acquiring)
    await move.end_source()

    rotation = await move.settle()

    assert rotation["state"] == "failed", rotation
    assert move.reason(rotation) == "source_ended"
    assert move.alerts == [("compute_rotation_failed", "source_ended")]
    assert move.r.cloud.created in (["first"], ["first", "t1"])
    assert (await move.candidate())["observed_state"] in {"terminated", "absent"}
    assert not [call for call in move.r.nodes.calls if call[0].startswith("transfer")]
    await move.remove_source()


async def test_a_replacement_the_move_never_recorded_is_released_too(move, monkeypatch):
    checkpoint = move.r.repo.checkpoint_operation

    async def lose_the_candidate(**kwargs):
        if (kwargs.get("result") or {}).get("candidate"):
            raise asyncpg.DeadlockDetectedError("deadlock detected")
        return await checkpoint(**kwargs)

    monkeypatch.setattr(move.r.repo, "checkpoint_operation", lose_the_candidate)

    async def blocked() -> bool:
        return (await rotation_of(move.r, move.r.allocation_id))["state"] == "blocked"

    await move.until(blocked)
    monkeypatch.setattr(move.r.repo, "checkpoint_operation", checkpoint)
    await move.end_source()
    rotation = await rotation_of(move.r, move.r.allocation_id)
    assert not rotation["result"].get("candidate")
    await move.r.repo.retry_operation(rotation["id"])

    # The replacement went on with its own copy only if it got there before the end.
    rotation = await move.settle()

    assert rotation["state"] == "failed", rotation
    assert (await move.candidate())["observed_state"] in {"terminated", "absent"}
    await move.remove_source()


async def test_a_copied_replacement_is_kept_until_an_administrator_cancels(move):
    await move.until(move.staged)
    await move.end_source()

    rotation = await move.settle()

    assert rotation["state"] == "blocked", rotation
    assert move.reason(rotation) == "source_ended_copy_kept"
    assert move.alerts == [("compute_rotation_failed", "source_ended_copy_kept")]
    assert "deletes that copy" in rotation["message"]
    assert (await move.candidate())["observed_state"] == "ready"
    assert move.r.cloud.released == []
    # Asking again changes nothing and leases nothing.
    await move.r.repo.retry_operation(rotation["id"])
    rotation = await move.settle()
    assert move.reason(rotation) == "source_ended_copy_kept"
    assert move.r.cloud.created == ["first", "t1"]
    with pytest.raises(StorageConflict) as kept:
        await move.remove_source()
    assert kept.value.code is ConflictCode.ROTATION_IN_PROGRESS

    assert "cancel" in public_operation(rotation)["allowed_actions"]
    await move.cancel_acknowledged(rotation, "source_ended_copy_kept")
    await run_all(move.r, move.db)

    candidate = await move.candidate()
    assert candidate["observed_state"] == "terminated"
    assert move.r.cloud.released == [candidate["external_id"]]
    await move.remove_source()


async def test_an_end_seen_only_after_a_failed_rollback_is_reported_before_a_cancel(move):
    """SSH fails first; the provider reports the end once the move has already blocked."""
    await move.until(move.staged)
    await move.end_source(observed=False)
    rotation = await move.settle()
    assert (rotation["state"], move.reason(rotation)) == ("blocked", "rotation_rollback_failed")
    with pytest.raises(StorageConflict) as switching:
        await move.r.repo.cancel_operation(rotation["id"])
    assert switching.value.code is ConflictCode.ROTATION_SWITCHING

    await move.observe_end()
    with pytest.raises(StorageConflict) as untold:
        await move.r.repo.cancel_operation(rotation["id"])
    assert untold.value.code is ConflictCode.ROTATION_SOURCE_ENDED
    assert (await move.candidate())["observed_state"] == "ready"

    await move.r.repo.retry_operation(rotation["id"])
    rotation = await move.settle()
    assert move.reason(rotation) == "source_ended_copy_kept"
    assert move.alerts[-1] == ("compute_rotation_failed", "source_ended_copy_kept")
    assert "cancel" in public_operation(rotation)["allowed_actions"]
    await move.cancel_acknowledged(rotation, "source_ended_copy_kept")
    await run_all(move.r, move.db)
    assert (await move.candidate())["observed_state"] == "terminated"
    await move.remove_source()


async def test_a_copy_is_not_released_while_the_old_host_is_silent(move, monkeypatch):
    """The first contact with a dead old node may be the refresh of an aged copy."""
    monkeypatch.setattr(compute_rotation, "_PRECOPY_FRESHNESS", timedelta(0))
    await move.until(move.staged)
    await move.end_source(observed=False)

    rotation = await move.settle()

    assert rotation["state"] == "blocked", rotation
    assert move.reason(rotation) == "source_silent_copy_kept"
    assert move.alerts[-1] == ("compute_rotation_blocked", "source_silent_copy_kept")
    assert (await move.candidate())["observed_state"] == "ready"
    # The old node answers again: the same replacement takes over.
    move.dead = False
    await move.r.hosts.record_host_heartbeat(host=move.host)
    monkeypatch.setattr(compute_rotation, "_VERIFY_TIMEOUT", timedelta(minutes=10))
    await move.r.repo.retry_operation(rotation["id"])
    rotation = await move.settle()
    assert rotation["state"] == "succeeded", rotation
    assert move.r.cloud.created == ["first", "t1"]


@pytest.mark.parametrize(
    ("observed", "reason", "other"),
    [
        (True, "source_ended_copy_kept", "source_silent_copy_kept"),
        (False, "source_silent_copy_kept", "source_ended_copy_kept"),
    ],
)
async def test_a_page_read_before_the_move_stopped_cannot_delete_the_copy(
    move, monkeypatch, observed, reason, other
):
    """Its Cancel button is accepted only with the reason that it never showed."""
    monkeypatch.setattr(compute_rotation, "_PRECOPY_FRESHNESS", timedelta(0))
    await move.until(move.staged)
    page = public_operation(await rotation_of(move.r, move.r.allocation_id))
    assert (page["state"], page["cancel_acknowledgement"]) == ("waiting", None)
    assert "cancel" in page["allowed_actions"]

    await move.end_source(observed=observed)
    rotation = await move.settle()

    assert (rotation["state"], move.reason(rotation)) == ("blocked", reason)
    for acknowledged in (page["cancel_acknowledgement"], other):
        with pytest.raises(StorageConflict) as unread:
            await move.r.repo.cancel_operation(rotation["id"], acknowledged_reason=acknowledged)
        assert unread.value.code is ConflictCode.ROTATION_COPY_UNACKNOWLEDGED
    # A retry not carried out yet has settled nothing: the copy is still at stake.
    rotation = await move.r.repo.retry_operation(rotation["id"])
    with pytest.raises(StorageConflict) as unread:
        await move.r.repo.cancel_operation(rotation["id"])
    assert unread.value.code is ConflictCode.ROTATION_COPY_UNACKNOWLEDGED
    assert (await move.candidate())["observed_state"] == "ready"
    assert await move.r.repo.list_operations(kinds=["discard"]) == []

    await move.cancel_acknowledged(rotation, reason)
    await run_all(move.r, move.db)
    assert (await move.candidate())["observed_state"] == "terminated"


async def test_a_cancel_that_keeps_the_copy_needs_no_acknowledgement_and_says_what_is_left(move):
    """The old server was released since, so the replacement stays."""
    await move.until(move.staged)
    await move.end_source()
    rotation = await move.settle()
    assert move.reason(rotation) == "source_ended_copy_kept"
    candidate = await move.candidate()
    await move.set_server(move.r.allocation_id, "release_committed_at=NOW()")
    view = await move.r.commands.operation_view(rotation)
    assert (view["allowed_actions"], view["cancel_acknowledgement"]) == (["cancel"], None)

    cancelled = await move.r.repo.cancel_operation(rotation["id"])

    assert cancelled["state"] == "cancelled"
    assert "Unless renewal is on, its lease ends" in cancelled["message"]
    assert "ca-transfer" in cancelled["message"]
    await run_all(move.r, move.db)
    kept = await move.r.repo.get_allocation(candidate["id"])
    assert (kept["observed_state"], kept["desired_state"]) == ("ready", "present")


STOPS = {
    "internal_error": asyncpg.DeadlockDetectedError("deadlock detected"),
    "resource_state_conflict": ValueError("unexpected"),
    "credential_unavailable": ComputeSecretError("no key"),
    "authentication_failed": ProviderError("authentication_failed", "Refused"),
}


@pytest.mark.parametrize("observed", [True, False])
async def test_a_stop_for_another_reason_still_asks_about_the_kept_copy(
    move, monkeypatch, observed
):
    monkeypatch.setattr(compute_rotation, "_PRECOPY_FRESHNESS", timedelta(0))
    await move.until(move.staged)
    await move.end_source(observed=observed)
    rotation = await move.settle()
    kept = "source_ended_copy_kept" if observed else "source_silent_copy_kept"
    assert move.reason(rotation) == kept
    mover = move.r.worker.reconciler.rotation
    resume = mover._resume

    for code, error in STOPS.items():

        async def stop(*args, error=error):
            raise error

        monkeypatch.setattr(mover, "_resume", stop)
        await move.r.repo.retry_operation(rotation["id"])
        rotation = await move.settle()
        assert (rotation["state"], move.reason(rotation)) == ("blocked", code)
        view = public_operation(rotation)
        assert (view["allowed_actions"], view["cancel_acknowledgement"]) == (
            ["retry", "cancel"],
            kept,
        )
        with pytest.raises(StorageConflict) as unread:
            await move.r.repo.cancel_operation(rotation["id"])
        assert unread.value.code is ConflictCode.ROTATION_COPY_UNACKNOWLEDGED

    monkeypatch.setattr(mover, "_resume", resume)
    await move.cancel_acknowledged(rotation, kept)
    await run_all(move.r, move.db)
    assert (await move.candidate())["observed_state"] == "terminated"


@pytest.mark.parametrize("said", [True, False])
@pytest.mark.parametrize("observed", [True, False])
async def test_no_single_storage_error_lets_a_plain_cancel_delete_the_copy(
    move, monkeypatch, observed, said
):
    """Each storage call of the run fails once, before it is made and after it is committed.

    The run starts where the move has already said that its replacement may hold the last copy, or
    where it is about to find that out.
    """
    monkeypatch.setattr(compute_rotation, "_PRECOPY_FRESHNESS", timedelta(0))
    await move.until(move.staged)
    await move.end_source(observed=observed)
    rotation = await move.settle() if said else await move.rotation()
    faults = StorageFaults(move.r.repo, monkeypatch)
    refused = {ConflictCode.ROTATION_COPY_UNACKNOWLEDGED, ConflictCode.ROTATION_SOURCE_ENDED}
    codes = set()

    for committed in (False, True):
        number = 0
        while True:
            number += 1
            async with move.db.acquire() as conn:
                await conn.execute(
                    """UPDATE agent_compute_operations SET state='waiting',next_attempt_at=NOW(),
                    step=$2,result=$3 WHERE id=$1""",
                    rotation["id"],
                    rotation["step"],
                    json.dumps(rotation["result"]),
                )
            operation = await move.r.repo.claim_operation(worker_id="rotation-test")
            assert operation["id"] == rotation["id"]
            with faults.at(number, committed=committed):
                await move.r.worker.execute_claimed(operation)
            stopped = await move.rotation()
            if stopped["state"] == "waiting" and not said and not observed:
                # Its server could not be read. The move has not run and goes on waiting.
                assert number == 1
                continue
            with pytest.raises(StorageConflict) as unread:
                await move.r.repo.cancel_operation(rotation["id"])
            assert unread.value.code in refused, (number, committed, stopped)
            if stopped["state"] == "blocked":
                codes.add(move.reason(stopped))
            else:
                assert number == 1
            if not faults.failed:
                break
        assert number > 5

    assert codes >= {
        "internal_error",
        "source_ended_copy_kept" if observed else "source_silent_copy_kept",
    }
    assert await move.r.repo.list_operations(kinds=["discard"]) == []
    assert (await move.candidate())["observed_state"] == "ready"


async def _last_heartbeat(move, seconds: int) -> None:
    async with move.db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_runner_hosts SET last_heartbeat_at=NOW()-make_interval(secs => $2) "
            "WHERE host=$1",
            move.host,
            float(seconds),
        )


async def _steps(move, number: int = 20) -> dict:
    for _ in range(number):
        await move.step()
    return await move.rotation()


async def test_a_copy_is_kept_when_the_old_server_died_a_moment_ago(move, monkeypatch):
    """Its last heartbeat is recent when the copy from it fails, and no other one comes."""
    monkeypatch.setattr(compute_rotation, "_PRECOPY_FRESHNESS", timedelta(0))
    await move.until(move.staged)
    move.dead = True
    await _last_heartbeat(move, 60)

    rotation = await _steps(move)
    assert (rotation["state"], rotation["step"]) == ("waiting", "releasing_candidate")
    assert "Waiting for a sign that the old server still runs" in rotation["message"]
    assert (await move.candidate())["observed_state"] == "ready"

    await _last_heartbeat(move, 91)
    rotation = await _steps(move)
    assert (rotation["state"], move.reason(rotation)) == ("blocked", "source_silent_copy_kept")
    assert (await move.candidate())["observed_state"] == "ready"
    assert await move.r.repo.list_operations(kinds=["discard"]) == []

    # It only restarted: the same replacement takes over.
    move.dead = False
    await move.r.hosts.record_host_heartbeat(host=move.host)
    monkeypatch.setattr(compute_rotation, "_VERIFY_TIMEOUT", timedelta(minutes=10))
    await move.r.repo.retry_operation(rotation["id"])
    rotation = await move.settle()
    assert rotation["state"] == "succeeded", rotation
    assert move.r.cloud.created == ["first", "t1"]


async def _waits_for_the_old_host(move, monkeypatch) -> dict:
    monkeypatch.setattr(compute_rotation, "_PRECOPY_FRESHNESS", timedelta(0))
    await move.until(move.staged)
    move.dead = True
    await _last_heartbeat(move, 60)
    rotation = await _steps(move)
    assert (rotation["state"], rotation["step"]) == ("waiting", "releasing_candidate")
    return rotation


async def test_a_cancel_while_waiting_for_the_old_host_has_to_acknowledge_the_copy(
    move, monkeypatch
):
    rotation = await _waits_for_the_old_host(move, monkeypatch)
    assert "deletes that copy" in rotation["message"]

    with pytest.raises(StorageConflict) as unread:
        await move.r.repo.cancel_operation(rotation["id"])

    assert unread.value.code is ConflictCode.ROTATION_COPY_UNACKNOWLEDGED
    assert await move.r.repo.list_operations(kinds=["discard"]) == []
    await move.cancel_acknowledged(rotation, "source_silent_copy_kept")
    await run_all(move.r, move.db)
    assert (await move.candidate())["observed_state"] == "terminated"


async def test_a_cancel_asks_nothing_once_a_new_heartbeat_ended_the_wait(move, monkeypatch):
    rotation = await _waits_for_the_old_host(move, monkeypatch)
    waiting = await move.candidate()
    move.dead = False
    await move.r.hosts.record_host_heartbeat(host=move.host)
    abandon = move.r.repo.abandon_candidate

    async def still_working(**kwargs):
        return None

    # The replacement's own work has to end first, so nothing is released yet.
    monkeypatch.setattr(move.r.repo, "abandon_candidate", still_working)
    rotation = await _steps(move, 4)
    assert (rotation["state"], rotation["step"]) == ("waiting", "releasing_candidate")
    assert (await move.candidate())["id"] == waiting["id"]
    assert public_operation(rotation)["cancel_acknowledgement"] is None

    monkeypatch.setattr(move.r.repo, "abandon_candidate", abandon)
    assert (await move.r.repo.cancel_operation(rotation["id"]))["state"] == "cancelled"


async def test_an_end_seen_while_waiting_for_the_old_host_keeps_the_copy(move, monkeypatch):
    monkeypatch.setattr(compute_rotation, "_PRECOPY_FRESHNESS", timedelta(0))
    await move.until(move.staged)
    move.dead = True
    await _last_heartbeat(move, 60)
    assert (await _steps(move))["step"] == "releasing_candidate"

    await move.observe_end()
    rotation = await _steps(move)

    assert (rotation["state"], move.reason(rotation)) == ("blocked", "source_ended_copy_kept")
    assert (await move.candidate())["observed_state"] == "ready"


async def test_a_failed_replacement_is_released_once_the_old_host_answers(move, monkeypatch):
    monkeypatch.setattr(compute_rotation, "_PRECOPY_FRESHNESS", timedelta(0))
    await move.until(move.staged)
    transfer = move.r.nodes.transfer

    async def refused(source, target, *args, **kwargs):
        if target.display_name == "t1-node":
            raise ProviderError("transfer_failed", "The copy broke")
        return await transfer(source, target, *args, **kwargs)

    monkeypatch.setattr(move.r.nodes, "transfer", refused)
    first = await move.candidate()

    async def waits() -> bool:
        return bool((await move.rotation())["result"].get("failing"))

    await move.until(waits)
    assert (await move.rotation())["state"] == "waiting"
    assert await move.r.repo.list_operations(kinds=["discard"]) == []

    # The heartbeats go on during the wait.
    monkeypatch.setattr(compute_rotation, "_VERIFY_TIMEOUT", timedelta(minutes=10))
    rotation = await move.settle()
    assert rotation["state"] == "succeeded", rotation
    [attempt] = rotation["result"]["attempts"]
    assert (attempt["candidate"], attempt["code"]) == (first["id"], "transfer_failed")
    assert (await move.r.repo.get_allocation(first["id"]))["observed_state"] == "terminated"
    assert move.r.cloud.created == ["first", "t1", "t2"]


@pytest.mark.parametrize("replaced", [True, False])
async def test_a_cancel_asks_nothing_once_the_old_host_answers_again(move, monkeypatch, replaced):
    """The kept replacement goes on, or is given up and another one is prepared."""
    monkeypatch.setattr(compute_rotation, "_PRECOPY_FRESHNESS", timedelta(0))
    await move.until(move.staged)
    await move.end_source(observed=False)
    rotation = await move.settle()
    first = await move.candidate()
    assert rotation["result"]["last_copy"] == {
        "candidate": first["id"],
        "reason": "source_silent_copy_kept",
    }
    move.dead = False
    await move.r.hosts.record_host_heartbeat(host=move.host)
    transfer = move.r.nodes.transfer

    async def refused(source, target, *args, **kwargs):
        if target.display_name == "t1-node":
            raise ProviderError("transfer_failed", "The copy broke")
        return await transfer(source, target, *args, **kwargs)

    async def running(**kwargs):
        return 1

    if replaced:
        monkeypatch.setattr(move.r.nodes, "transfer", refused)
    else:
        monkeypatch.setattr(move.r.repo, "running_attempts", running)
    await move.r.repo.retry_operation(rotation["id"])

    async def went_on() -> bool:
        if replaced and len(await successor_of(move.db, move.r.allocation_id)) == 2:
            # Its first copy is made, and the move waits.
            monkeypatch.setattr(move.r.repo, "running_attempts", running)
        rotation = await move.rotation()
        return rotation["step"] in {"waiting_for_idle", "draining"} and rotation["state"] == (
            "waiting"
        )

    await move.until(went_on)

    rotation = await move.rotation()
    view = public_operation(rotation)
    assert "cancel" in view["allowed_actions"]
    assert view["cancel_acknowledgement"] is None
    candidates = await successor_of(move.db, move.r.allocation_id)
    assert len(candidates) == (2 if replaced else 1)
    assert rotation["result"]["candidate"]["id"] == candidates[-1]["id"]
    assert (await move.r.repo.cancel_operation(rotation["id"]))["state"] == "cancelled"


async def test_a_replacement_that_ended_is_not_kept_for_a_silent_host(move, monkeypatch):
    monkeypatch.setattr(compute_rotation, "_PRECOPY_FRESHNESS", timedelta(0))
    await move.until(move.staged)
    await move.end_source(observed=False)
    rotation = await move.settle()
    ended = await move.candidate()
    await move.set_server(ended["id"], "observed_state='terminated'")
    await move.r.repo.retry_operation(rotation["id"])

    async def given_up() -> bool:
        return bool(await move.r.repo.list_operations(kinds=["discard"]))

    await move.until(given_up)

    assert not (await move.rotation())["result"].get("last_copy")


@pytest.mark.parametrize("observed", [True, False])
async def test_a_replacement_already_given_up_is_not_said_to_be_kept(move, monkeypatch, observed):
    """The worker stopped after it queued the release and before the move recorded it."""
    repo = move.r.repo
    checkpoint, commit = repo.checkpoint_operation, repo.commit_candidate_release

    async def lose_the_release(**kwargs):
        if ((kwargs.get("result") or {}).get("candidate") or {}).get("discard_id"):
            raise asyncpg.DeadlockDetectedError("deadlock detected")
        return await checkpoint(**kwargs)

    async def not_yet(**kwargs):
        return {"release_committed": False, "blocked_reasons": []}

    async def fails_to_stop(node, *args, **kwargs):
        raise ProviderError("drain_failed", "The Host did not stop")

    await move.until(move.staged)
    monkeypatch.setattr(repo, "checkpoint_operation", lose_the_release)
    monkeypatch.setattr(repo, "commit_candidate_release", not_yet)
    monkeypatch.setattr(move.r.nodes, "stop", fails_to_stop)

    async def blocked() -> bool:
        return (await rotation_of(move.r, move.r.allocation_id))["state"] == "blocked"

    await move.until(blocked)
    rotation = await rotation_of(move.r, move.r.allocation_id)
    [discard] = await repo.list_operations(kinds=["discard"])
    assert "discard_id" not in rotation["result"]["candidate"]
    monkeypatch.setattr(repo, "checkpoint_operation", checkpoint)
    await move.end_source(observed=observed)
    await repo.retry_operation(rotation["id"])

    async def looked_again() -> bool:
        return (await rotation_of(move.r, move.r.allocation_id))["state"] not in {
            "pending",
            "running",
        }

    await move.until(looked_again)

    rotation = await rotation_of(move.r, move.r.allocation_id)
    assert rotation["result"]["candidate"]["discard_id"] == discard["id"]
    if observed:
        assert (rotation["state"], move.reason(rotation)) == ("failed", "source_ended")
    else:
        assert (rotation["state"], rotation["step"]) == ("waiting", "releasing_candidate")
    monkeypatch.setattr(repo, "commit_candidate_release", commit)
    given_up = await move.candidate()

    async def released() -> bool:
        return (await repo.get_operation(discard["id"]))["state"] == "succeeded"

    await move.until(released)
    assert move.r.cloud.released == [given_up["external_id"]]


@pytest.mark.parametrize("handed_back", [False, True])
async def test_a_replacement_with_the_final_copy_is_started_again_not_rolled_back(
    move, monkeypatch, handed_back
):
    """The old server ends while its Host starts on the replacement, or on its way back."""
    monkeypatch.setattr(compute_rotation, "_VERIFY_TIMEOUT", timedelta(minutes=10))
    monkeypatch.setattr(compute_rotation, "_RESTART_TIMEOUT", timedelta(minutes=10))
    nodes = move.r.nodes
    deploy = nodes.deploy
    failed = False

    async def fail_to_start(node, *args, **kwargs):
        nonlocal failed
        if node.display_name == "first-node" and handed_back and not move.dead:
            await move.end_source()
            raise ProviderError("ssh_connection_failed", "SSH verification failed")
        if node.display_name == "t1-node" and not failed:
            failed = True
            if not handed_back:
                await move.end_source()
            raise ProviderError("deployment_failed", "The Host did not start")
        return await deploy(node, *args, **kwargs)

    monkeypatch.setattr(nodes, "deploy", fail_to_start)

    rotation = await move.settle()

    assert failed
    assert rotation["state"] == "blocked", rotation
    assert move.reason(rotation) == "source_ended_copy_kept"
    assert move.alerts[-1] == ("compute_rotation_failed", "source_ended_copy_kept")
    candidate = await move.candidate()
    assert candidate["observed_state"] == "ready"
    # The Host belongs to the replacement, so its chats are not lost with the old server.
    assert await move.serving_server() == candidate["id"]
    assert "cancel" not in public_operation(rotation)["allowed_actions"]
    with pytest.raises(StorageConflict) as switching:
        await move.r.repo.cancel_operation(rotation["id"])
    assert switching.value.code is ConflictCode.ROTATION_SWITCHING

    await move.r.repo.retry_operation(rotation["id"])
    rotation = await move.settle()

    assert rotation["state"] == "succeeded", rotation
    assert ("deploy-reenroll" if handed_back else "deploy", "t1-node") in nodes.calls
    assert ("wipe", "first-node") not in nodes.calls
    assert ("revoke", "gone->t1-node") in nodes.calls
    assert await move.serving_server() == candidate["id"]


async def test_cleanup_ends_when_the_old_server_ended_first(move, monkeypatch):
    monkeypatch.setattr(compute_rotation, "_VERIFY_TIMEOUT", timedelta(minutes=10))
    revoke = move.r.nodes.revoke_transfer

    async def end_then_revoke(source, target):
        if not move.dead:
            move.dead = True
            raise ProviderError("ssh_connection_failed", "SSH verification failed")
        return await revoke(source, target)

    monkeypatch.setattr(move.r.nodes, "revoke_transfer", end_then_revoke)

    async def cleaning_up() -> bool:
        return move.dead

    await move.until(cleaning_up)
    await move.observe_end()
    rotation = await move.settle()
    assert rotation["state"] == "succeeded", rotation
    assert move.alerts == [("compute_rotation_cleanup_failed", "ssh_connection_failed")]


async def test_cleanup_does_nothing_on_a_server_whose_release_is_committed(move, monkeypatch):
    """An administrator released the old server while the cleanup waited to reach it."""
    monkeypatch.setattr(compute_rotation, "_VERIFY_TIMEOUT", timedelta(minutes=10))
    r = move.r
    revoke = r.nodes.revoke_transfer
    deferred = False

    async def refused_once(source, target):
        nonlocal deferred
        if not deferred:
            deferred = True
            raise ProviderError("ssh_connection_failed", "SSH verification failed")
        await revoke(source, target)

    monkeypatch.setattr(r.nodes, "revoke_transfer", refused_once)
    # The provider has not confirmed the release, so the server is not known to have ended.
    monkeypatch.setattr(r.worker.reconciler.release, "committed", _still_releasing(r))

    async def cleanup_deferred() -> bool:
        return deferred

    await move.until(cleanup_deferred)
    # The cleanup would have started Docker, without which the release waits.
    r.nodes.start_docker("first-node")
    source = await r.repo.get_allocation(r.allocation_id)
    await r.commands.retire(
        source["id"],
        RetireComputeRequest(request_id="by-hand", expected_revision=source["revision"]),
        actor="admin",
    )

    async def moved() -> bool:
        return (await rotation_of(r, r.allocation_id))["state"] != "waiting"

    await move.until(moved)

    assert (await rotation_of(r, r.allocation_id))["state"] == "succeeded"
    source = await r.repo.get_allocation(r.allocation_id)
    assert source["release_committed_at"] and source["observed_state"] == "ready"
    # Only the replacement is reached: the old node's address may be another machine's now.
    candidate = await move.candidate()
    assert [call for call in r.nodes.calls if call[0] in {"revoke", "wipe"}] == [
        ("revoke", "gone->t1-node")
    ]
    assert await move.serving_server() == candidate["id"]
    assert len(await r.repo.list_operations(kinds=["retire"])) == 1


@pytest.mark.parametrize("released", ["replacement", "both", None])
async def test_cleanup_does_nothing_on_a_replacement_that_left(move, monkeypatch, released):
    """The replacement was released, or its provider ended it, before the key was removed."""
    monkeypatch.setattr(compute_rotation, "_VERIFY_TIMEOUT", timedelta(minutes=10))
    r = move.r
    revoke = r.nodes.revoke_transfer
    left = False

    async def unreachable(source, target):
        nonlocal left
        if target is not None:
            left = True
            raise ProviderError("ssh_connection_failed", "SSH verification failed")
        await revoke(source, target)

    monkeypatch.setattr(r.nodes, "revoke_transfer", unreachable)

    async def cleanup_deferred() -> bool:
        return left

    await move.until(cleanup_deferred)
    candidate = await move.candidate()
    await move.set_server(
        candidate["id"],
        "release_committed_at=NOW()" if released else "observed_state='terminated'",
    )
    if released == "both":
        await move.set_server(r.allocation_id, "release_committed_at=NOW()")

    rotation = await move.settle()

    calls = [call for call in r.nodes.calls if call[0] in {"revoke", "wipe"}]
    source = await r.repo.get_allocation(r.allocation_id)
    if released == "both":
        assert rotation["state"] == "succeeded", rotation
        assert calls == [("revoke", "gone->gone")]
        assert await r.repo.list_operations(kinds=["retire"]) == []
        return
    if released:
        assert rotation["state"] == "succeeded", rotation
        assert calls == [("revoke", "first-node->gone"), ("wipe", "first-node")]
        assert source["observed_state"] == "terminated"
        return
    # The old server holds the last copy of the Host's files: it is neither wiped nor released.
    assert (rotation["state"], move.reason(rotation)) == ("failed", "replacement_ended")
    assert "It holds the Host's files as they were at the move." in rotation["message"]
    assert "start Docker" in rotation["message"]
    assert move.alerts[-1] == ("compute_rotation_failed", "replacement_ended")
    assert calls == [("revoke", "first-node->gone")]
    assert (source["observed_state"], source["desired_state"]) == ("ready", "present")
    assert r.cloud.released == []


@pytest.mark.parametrize("lost", ["answer", "checkpoint"])
async def test_an_old_copy_whose_deletion_had_begun_is_not_said_to_be_there(
    move, monkeypatch, lost
):
    """The replacement ends after the old copy was deleted and before the move could save that."""
    monkeypatch.setattr(compute_rotation, "_VERIFY_TIMEOUT", timedelta(minutes=10))
    r = move.r
    wipe, checkpoint = r.nodes.wipe, r.repo.checkpoint_operation

    async def wiped(*args):
        await wipe(*args)
        if lost == "answer":
            raise ProviderError("ssh_connection_failed", "SSH verification failed")

    async def saved(**kwargs):
        if lost == "checkpoint" and (kwargs.get("result") or {}).get("source_wiped"):
            raise asyncpg.DeadlockDetectedError("deadlock detected")
        return await checkpoint(**kwargs)

    monkeypatch.setattr(r.nodes, "wipe", wiped)
    monkeypatch.setattr(r.repo, "checkpoint_operation", saved)

    async def deferred() -> bool:
        return ("wipe", "first-node") in r.nodes.calls

    await move.until(deferred)
    await move.set_server((await move.candidate())["id"], "observed_state='terminated'")

    rotation = await move.settle()

    assert (rotation["state"], move.reason(rotation)) == ("failed", "replacement_ended")
    assert "they may be gone" in rotation["message"]
    assert "holds the Host's files" not in rotation["message"]
    assert r.nodes.calls.count(("wipe", "first-node")) == 1
    source = await r.repo.get_allocation(r.allocation_id)
    assert (source["observed_state"], source["desired_state"]) == ("ready", "present")


def _still_releasing(r):
    async def committed(operation, allocation):
        await r.worker.reconciler.steps.wait(operation, "releasing", "Waiting for the provider.")

    return committed


@pytest.mark.parametrize("handed_over", [False, True])
async def test_a_move_whose_old_server_was_released_leaves_its_replacement_a_server(
    move, monkeypatch, handed_over
):
    """An administrator released the old server while the move was blocked.

    One that could still be cancelled now refuses that release, so the pair is created as an older
    control plane left it.
    """
    r = move.r
    issued = []

    async def interrupted(*args, **kwargs):
        issued.extend(hash_secret(arg.get_secret_value()) for arg in args if _is_token(arg))
        raise RuntimeError("the worker met a defect")

    if handed_over:
        monkeypatch.setattr(r.nodes, "deploy", interrupted)
    else:
        await move.until(move.staged)
        monkeypatch.setattr(r.nodes, "stop", interrupted)
        monkeypatch.setattr(r.worker.reconciler.rotation, "_drained", interrupted)
    rotation = await move.settle()
    assert (rotation["state"], move.reason(rotation)) == ("blocked", "internal_error")
    assert len(issued) == (1 if handed_over else 0)
    candidate = await move.candidate()

    async def retire(server: dict, request_id: str) -> None:
        await r.commands.retire(
            server["id"],
            RetireComputeRequest(request_id=request_id, expected_revision=server["revision"]),
            actor="admin:owner",
        )

    # Committed, but not carried out: the move still waits for the release.
    release = r.cloud.release

    async def unreachable(ref, intent):
        raise ProviderError("temporarily_unavailable", "Try again", retryable=True)

    monkeypatch.setattr(r.cloud, "release", unreachable)
    with monkeypatch.context() as older:
        if not handed_over:
            older.setattr(type(r.repo), "_require_no_move", AsyncMock())
        await retire(await r.repo.get_allocation(r.allocation_id), "release-source")
    # The move stopped the old node after the final copy.
    r.nodes.start_docker("first-node")

    async def committed() -> bool:
        source = await r.repo.get_allocation(r.allocation_id)
        return source["release_committed_at"] is not None

    await move.until(committed)
    assert (await r.commands.operation_view(rotation))["allowed_actions"] == []
    with pytest.raises(StorageConflict) as releasing:
        await r.repo.cancel_operation(rotation["id"])
    assert releasing.value.code is ConflictCode.RELEASE_COMMITTED

    monkeypatch.setattr(r.cloud, "release", release)
    await run_all(r, move.db)
    assert (await r.repo.get_allocation(r.allocation_id))["observed_state"] == "terminated"
    assert (await r.commands.operation_view(rotation))["allowed_actions"] == ["cancel"]
    async with move.db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET state='running' WHERE id=$1", rotation["id"]
        )
        with pytest.raises(StorageConflict) as running:
            await r.repo.cancel_operation(rotation["id"])
        assert running.value.code is ConflictCode.OPERATION_IN_FLIGHT
        # An older version ended a move as `unknown` after an unexpected error.
        await conn.execute(
            "UPDATE agent_compute_operations SET state=$2 WHERE id=$1",
            rotation["id"],
            "unknown" if handed_over else "blocked",
        )

    assert (await r.repo.cancel_operation(rotation["id"]))["state"] == "cancelled"

    await run_all(r, move.db)
    kept = await r.repo.get_allocation(candidate["id"])
    assert (kept["observed_state"], kept["desired_state"]) == ("ready", "present")
    assert kept["predecessor_id"] is None
    assert await r.repo.list_operations(kinds=["discard"]) == []
    async with move.db.acquire() as conn:
        assert not await conn.fetch(
            "SELECT 1 FROM agent_host_admission_holds WHERE purpose='rotation'"
        )
        if handed_over:
            assert await host_compute_admission(conn, move.host) == (True, True)
    for token in issued:
        assert not await r.hosts.consume_enroll_token(token_hash=token, host=move.host)
    assert [host["host"] for host in kept["hosts"]] == ([move.host] if handed_over else [])

    # The old server's records go while the replacement lives, which is extended and released.
    await move.remove_source()
    assert await r.repo.get_allocation(r.allocation_id) is None
    await extend_lease(r, move.db, candidate["id"], monkeypatch)
    # The copy ended Docker there, and the replacement's Host never started.
    r.nodes.start_docker("t1-node")
    await retire(await r.repo.get_allocation(candidate["id"]), "release-replacement")
    await run_all(r, move.db)
    kept = await r.repo.get_allocation(candidate["id"])
    assert kept["observed_state"] == "terminated"
    await r.repo.remove_allocation(allocation_id=kept["id"], expected_revision=kept["revision"])
    assert await r.repo.get_allocation(candidate["id"]) is None


def _is_token(value) -> bool:
    return isinstance(value, SecretStr)


async def extend_lease(r, db, allocation_id: str, monkeypatch) -> None:
    target = datetime.now(UTC) + timedelta(hours=40)

    async def extend(ref, request):
        observation = r.cloud.experiments[ref.external_id].model_copy(
            update={"expires_at": request.target_expires_at, "observed_at": datetime.now(UTC)}
        )
        r.cloud.experiments[ref.external_id] = observation
        return ProviderReceipt(outcome="confirmed", resource=ref, observation=observation)

    monkeypatch.setattr(r.cloud, "extend", extend)
    operation = await r.commands.extend(
        allocation_id,
        ExtendComputeRequest(request_id="extend", target_expires_at=target, reason="Keep it"),
        actor="admin",
    )
    await run_all(r, db)
    assert (await r.repo.get_operation(operation["id"]))["state"] == "succeeded"
    assert (await r.repo.get_allocation(allocation_id))["expires_at"] == target
