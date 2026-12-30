"""Real Postgres checks for which containers a moved group left behind on a host."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import json
import pathlib
import shlex
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.support.compute_workflow import rig, run_next
from tests.support.deletions import OwningHost
from tests.support.follow_ups import append_follow_up
from tests.support.host_calls import Asked, listed_sandbox
from tests.support.host_docker import Docker, probe, service as host_service
from tests.support.sandbox_deletions import request_delete, worker_fence
from tests.support.sandbox_restores import (
    RESTORE_HOST as _RESTORE_HOST,
    age_restore_failure as _age_restore_failure,
    claim_on_host as _claim,
    covered as _covered,
    enrol_host as _host,
    reserve as _reserve,
    sandbox_fence as _fence,
    state as _state,
)
from tests.unit.test_compute_host_bootstrap import _host_archives, _run_inventory
from tests.unit.test_sandbox_deletion_backup import _Manager

from cloud_agent.ports.external.compute_provider import ProviderReceipt
from cloud_agent.ports.external.host_bootstrap import default_namespace
from cloud_agent.providers.compute.host_bootstrap import SshHostBootstrap
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.storage._sql.hosts import (
    authorize_superseded_removals,
    superseded_containers,
    superseded_removal_request_id,
)
from cloud_agent_host.archive.sandbox_checkpoints import (
    SandboxCheckpointReceipt,
    SandboxCheckpointStore,
)
from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
from cloud_agent_host.member_manifest import SharedMemberManifest
from cloud_agent_host.supervisor.sandbox_deletion_backup import (
    ArchiveIdentity,
    SandboxDeletionBackupService,
)
from cloud_agent_shared.sandbox_restore import INVALID_REPORTS_OF_ONE_HOST, RESTORE_RETRY_DELAYS_S

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


def _held(job: dict, *, generation: int = 1, container_id: str = "container-aa") -> dict:
    """One container as a host's Sandbox Manager lists it."""
    return {
        "sandbox_id": "asbx_restore",
        "generation": generation,
        "container_id": container_id,
        "origin_thread_id": job["thread_id"],
    }


async def _superseded(pool, host: str, *held: dict) -> list[dict]:
    """What ``SUPERSEDED_CONTAINER_SQL`` matches now, authorizing nothing."""
    async with pool.acquire() as conn:
        return await superseded_containers(conn, host, list(held))


async def _authorize(store: Storage, host: str, *held: dict) -> list[dict]:
    return await store.compute_resources.authorize_superseded_removals(
        host=host, containers=list(held), operation_id=None
    )


async def _handed_over(pool, store: Storage) -> tuple[dict, dict]:
    """A covered group whose host was removed, and the turn that will restore it."""
    job, _ = await _covered(pool, store)
    follow_up = await append_follow_up(
        pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    assert await store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    assert (await _state(pool))["state"] == "cold"
    return job, follow_up


async def _deletion(pool, state: str) -> None:
    """Put the group's deletion in ``state``, with the receipt that state requires."""
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET deletion_state = $1, deletion_request_id = 'request-1', "
            "deletion_archive_key = 's3://bucket/archive.tar', deletion_sha256 = $2, "
            "deletion_size_bytes = 1 WHERE id = 'asbx_restore'",
            state,
            "d" * 64,
        )


async def _fail_restore(
    store: Storage, follow_up: dict, *, reason: str = "sandbox_checkpoint_invalid"
) -> None:
    claim = await _claim(store, "runner-c", _RESTORE_HOST)
    assert claim is not None and claim["id"] == follow_up["id"]
    assert await store.attempt_commands.release_claim(
        job_id=follow_up["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        reason=reason,
        retry_after_seconds=0,
    )


async def test_a_group_handed_over_and_never_resumed_leaves_its_container(
    job_pool, job_store: Storage
):
    """Nobody writes to the chat again: its group stays cold, and still lets go."""
    job, _ = await _handed_over(job_pool, job_store)
    container = _held(job)

    assert await _superseded(job_pool, "runner-a", container) == [container]
    # Only that exact container, of that group, under that generation.
    assert await _superseded(job_pool, "runner-a", _held(job, container_id="container-x")) == []
    assert await _superseded(job_pool, "runner-a", _held(job, generation=2)) == []
    assert (
        await _superseded(job_pool, "runner-a", {**container, "origin_thread_id": "athr_x"}) == []
    )
    assert await _superseded(job_pool, "runner-b", container) == []
    assert await _superseded(job_pool, "runner-a", {**container, "sandbox_id": "asbx_x"}) == []
    # The container stays while its group has no checkpoint to restore from.
    async with job_pool.acquire() as conn:
        await conn.execute("UPDATE agent_sandbox_checkpoints SET state = 'deleted'")
    assert await _superseded(job_pool, "runner-a", container) == []


async def test_a_group_still_on_its_host_keeps_its_container(job_pool, job_store: Storage):
    job, _ = await _covered(job_pool, job_store)
    # Stopped and covered, but not handed over: the host may start it again.
    assert await _superseded(job_pool, "runner-a", _held(job)) == []


@pytest.mark.parametrize("deletion_state", ["pending"])
async def test_a_group_being_deleted_keeps_its_container_for_the_deletion(
    job_pool, job_store: Storage, deletion_state: str
):
    job, _ = await _handed_over(job_pool, job_store)
    await _deletion(job_pool, deletion_state)
    assert await _superseded(job_pool, "runner-a", _held(job)) == []


async def test_the_old_container_lets_go_through_the_restore_and_after_it(
    job_pool, job_store: Storage
):
    """Once true, the answer holds whatever the group does next."""
    job, follow_up = await _handed_over(job_pool, job_store)
    old = _held(job)
    assert await _superseded(job_pool, "runner-a", old) == [old]

    await _host(job_store, "runner-c", _RESTORE_HOST)
    claim = await _claim(job_store, "runner-c", _RESTORE_HOST)
    assert claim is not None and claim["id"] == follow_up["id"]
    # Restoring: the group counts on its checkpoint, never on the old container.
    assert await _superseded(job_pool, "runner-a", old) == [old]

    reserved = await _reserve(job_store, follow_up, claim, "runner-c")
    assert await job_store.sandbox.mark_thread_sandbox_running(
        **_fence(follow_up, claim, reserved),
        container_id="container-c",
        context_status="restored",
    )
    assert (await _state(job_pool))["restore_checkpoint_id"] is None
    # Running from a newer generation: the old container holds nothing needed.
    assert await _superseded(job_pool, "runner-a", old) == [old]
    # The group's own container never goes.
    current = _held(job, generation=2, container_id="container-c")
    assert await _superseded(job_pool, "runner-c", current) == []
    async with job_pool.acquire() as conn:
        await conn.execute("UPDATE agent_sandboxes SET state = 'stopped' WHERE id = 'asbx_restore'")
    assert await _superseded(job_pool, "runner-c", current) == []
    assert await _superseded(job_pool, "runner-a", old) == [old]
    # Its new host's machine went away: the old container may be all there is.
    async with job_pool.acquire() as conn:
        await conn.execute("UPDATE agent_sandboxes SET state = 'lost' WHERE id = 'asbx_restore'")
    assert await _superseded(job_pool, "runner-a", old) == []


@pytest.mark.parametrize("known_by", ["checkpoint", "attempt"])
async def test_the_first_server_of_a_group_deleted_on_another_one_can_be_released(
    job_pool, job_store: Storage, tmp_path, monkeypatch, capsys, known_by
):
    """Its files name a group whose end is recorded only for the other server."""
    _, follow_up = await _handed_over(job_pool, job_store)
    await _host(job_store, "runner-c", _RESTORE_HOST)
    claim = await _claim(job_store, "runner-c", _RESTORE_HOST)
    reserved = await _reserve(job_store, follow_up, claim, "runner-c")
    assert await job_store.sandbox.mark_thread_sandbox_running(
        **_fence(follow_up, claim, reserved),
        container_id="container-c",
        context_status="restored",
    )
    store = SandboxCheckpointStore(_host_archives(tmp_path) / "checkpoints")
    recorded_receipt = await _recorded_receipt(job_pool)
    receipt = recorded_receipt.model_copy(update={"checkpoint_id": "f" * 32})
    store.save(receipt)
    whole = store._path("asbx_restore")
    whole.with_suffix(".owed.json").write_text("{}")
    whole.with_name(f".{whole.name}.x1y2z3.tmp").write_text("")

    async def orphaned(host: str = "runner-a") -> bool:
        recorded = await job_store.compute_resources.recorded_host_state(host=host)
        return _run_inventory(tmp_path, monkeypatch, capsys, recorded)["orphan_state"]

    assert await orphaned() is True
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_attempts SET status = 'aborted', finished_at = NOW() "
            "WHERE status = 'running'"
        )
        await conn.execute(
            "UPDATE agent_jobs SET state = 'cancelled' WHERE state IN ('queued', 'running')"
        )
        await conn.execute("UPDATE agent_thread_sandbox_memberships SET active_attempt_id = NULL")
        await conn.execute(
            "UPDATE agent_sandboxes SET state = 'stopped', active_operation_count = 0"
        )
        if known_by == "checkpoint":
            await conn.execute("UPDATE agent_attempts SET host_id = NULL")
        else:
            await conn.execute("DELETE FROM agent_sandbox_checkpoints")
    assert await request_delete(job_store, "asbx_restore", discard=True) == "accepted"
    deletion = await job_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert await orphaned() is True
    assert await job_store.sandbox.complete_admin_sandbox_discard(**worker_fence(deletion))

    recorded = await job_store.compute_resources.recorded_host_state(host="runner-a")
    assert (recorded["deletions"], recorded["erased"]) == ({}, {})
    assert recorded["deleted"] == {"asbx_restore": 2}
    assert await orphaned() is False
    assert await orphaned("runner-b") is True


async def test_a_failed_restore_leaves_its_container_behind_until_the_group_is_lost(
    job_pool, job_store: Storage
):
    job, follow_up = await _handed_over(job_pool, job_store)
    await _host(job_store, "runner-c", _RESTORE_HOST)
    await _fail_restore(job_store, follow_up)
    assert (await _state(job_pool))["state"] == "cold"
    failed = _held(job, generation=2, container_id="container-failed")
    old = _held(job)

    assert await _superseded(job_pool, "runner-c", failed) == [failed]
    assert await _superseded(job_pool, "runner-a", old) == [old]
    # The failed restore's container was made here; another host's is not it.
    assert await _superseded(job_pool, "runner-a", failed) == []

    for attempt in range(2, INVALID_REPORTS_OF_ONE_HOST + 1):
        await _age_restore_failure(job_pool, RESTORE_RETRY_DELAYS_S[attempt - 2])
        await _fail_restore(job_store, follow_up)
    assert (await _state(job_pool))["state"] == "lost"
    # Every restore failed: what any host still holds may be the only good copy.
    assert await _superseded(job_pool, "runner-a", old) == []
    assert await _superseded(job_pool, "runner-c", failed) == []
    # Lost before any authorization: nothing is authorized or recorded.
    assert await _authorize(job_store, "runner-a", old) == []
    async with job_pool.acquire() as conn:
        assert not await conn.fetchval("SELECT count(*) FROM agent_superseded_container_removals")


async def _restored(pool, store: Storage, follow_up: dict) -> dict:
    """Restore the group on ``runner-c``, settle the turn, and stop its container."""
    await _host(store, "runner-c", _RESTORE_HOST)
    claim = await _claim(store, "runner-c", _RESTORE_HOST)
    assert claim is not None and claim["id"] == follow_up["id"]
    reserved = await _reserve(store, follow_up, claim, "runner-c")
    assert await store.sandbox.mark_thread_sandbox_running(
        **_fence(follow_up, claim, reserved),
        container_id="container-c",
        context_status="restored",
    )
    return claim


async def test_a_group_deleted_after_its_restore_keeps_nothing(job_pool, job_store: Storage):
    """The deletion path itself leaves the group ``lost`` and ``deleted``."""
    job, follow_up = await _handed_over(job_pool, job_store)
    claim = await _restored(job_pool, job_store, follow_up)
    assert await job_store.attempt_commands.transition(
        job_id=follow_up["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        to_state="failed",
    )
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET state = 'stopped', idle_deadline = NULL "
            "WHERE id = 'asbx_restore'"
        )
    old = _held(job)
    assert await _superseded(job_pool, "runner-a", old) == [old]

    assert await request_delete(job_store, "asbx_restore", discard=True) == "accepted"
    # Its deletion owns it until done.
    assert await _superseded(job_pool, "runner-a", old) == []
    deletion = await job_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert deletion is not None and deletion["id"] == "asbx_restore"
    assert await job_store.sandbox.complete_admin_sandbox_discard(**worker_fence(deletion))
    async with job_pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT state, deletion_state FROM agent_sandboxes WHERE id = 'asbx_restore'"
        )
    assert dict(row) == {"state": "lost", "deletion_state": "deleted"}
    assert await _superseded(job_pool, "runner-a", old) == [old]


async def test_a_newer_generation_without_a_container_keeps_the_old_one(
    job_pool, job_store: Storage
):
    """Past the old generation, but neither restoring nor holding a container yet."""
    job, _ = await _handed_over(job_pool, job_store)
    await _host(job_store, "runner-c", _RESTORE_HOST)
    claim = await _claim(job_store, "runner-c", _RESTORE_HOST)
    assert claim is not None
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET state = 'starting', restore_checkpoint_id = NULL "
            "WHERE id = 'asbx_restore'"
        )
    assert await _superseded(job_pool, "runner-a", _held(job)) == []


async def _fail_restores_until_lost(pool, store: Storage, follow_up: dict) -> None:
    for attempt in range(1, INVALID_REPORTS_OF_ONE_HOST + 1):
        if attempt > 1:
            await _age_restore_failure(pool, RESTORE_RETRY_DELAYS_S[attempt - 2])
        await _fail_restore(store, follow_up)
    assert (await _state(pool))["state"] == "lost"


async def test_an_authorization_recorded_first_stands_once_the_group_is_lost(
    job_pool, job_store: Storage
):
    """The removal may already have run: a later ``lost`` takes nothing back."""
    job, follow_up = await _handed_over(job_pool, job_store)
    await _host(job_store, "runner-c", _RESTORE_HOST)
    old = _held(job)
    request_id = superseded_removal_request_id("runner-a", old)

    authorized = await _authorize(job_store, "runner-a", old)
    assert authorized == [{**old, "request_id": request_id}]
    await _fail_restores_until_lost(job_pool, job_store, follow_up)
    assert await _superseded(job_pool, "runner-a", old) == []
    # A retry sends the same request for what was authorized, and only that.
    assert await _authorize(job_store, "runner-a", old) == authorized
    # Another container of the group is not authorized with it.
    assert await _authorize(job_store, "runner-a", _held(job, container_id="container-x")) == (
        authorized
    )
    assert await _authorize(job_store, "runner-b", old) == []
    # Unconfirmed, it is resent even once the host no longer lists it.
    assert await _authorize(job_store, "runner-a") == authorized
    assert await job_store.compute_resources.superseded_removals(hosts=["runner-a"]) == 0
    assert (await job_store.compute_resources.recorded_host_state(host="runner-a"))[
        "removals"
    ] == {}
    await job_store.compute_resources.record_superseded_removal(request_id=request_id)
    assert await _authorize(job_store, "runner-a") == []
    assert await job_store.compute_resources.superseded_removals(hosts=["runner-a"]) == 1
    assert await job_store.compute_resources.superseded_removals(hosts=["runner-b"]) == 0
    # What runner-a keeps on disk and the control plane recorded: the checkpoint
    # the group moved by, and the confirmed removal.
    recorded = await job_store.compute_resources.recorded_host_state(host="runner-a")
    assert list(recorded["checkpoints"]) == ["asbx_restore"]
    assert recorded["checkpoints"]["asbx_restore"] == {
        key: value
        for key, value in (await _recorded_receipt(job_pool)).as_dict().items()
        if key not in ("created_at", "members", "durations_ms")
    }
    assert recorded["removals"] == {
        request_id: {
            "thread_id": job["thread_id"],
            "sandbox_id": "asbx_restore",
            "generation": 1,
            "container_id": "container-aa",
        }
    }
    assert await job_store.compute_resources.recorded_host_state(host="runner-c") == {
        "checkpoints": {},
        "removals": {},
        "deletions": {},
        "aborted": {},
        "erased": {},
        "deleted": {},
    }
    async with job_pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT host, sandbox_id, generation, container_id, removed_at "
            "FROM agent_superseded_container_removals"
        )
    assert row is not None and row["removed_at"] is not None
    assert (row["host"], row["sandbox_id"], row["generation"], row["container_id"]) == (
        "runner-a",
        "asbx_restore",
        1,
        "container-aa",
    )


async def test_a_group_becoming_lost_waits_for_an_authorization_under_way(
    job_pool, job_store: Storage
):
    """Both take the group's row: the one that commits first decides."""
    job, follow_up = await _handed_over(job_pool, job_store)
    await _host(job_store, "runner-c", _RESTORE_HOST)
    for attempt in range(1, INVALID_REPORTS_OF_ONE_HOST):
        if attempt > 1:
            await _age_restore_failure(job_pool, RESTORE_RETRY_DELAYS_S[attempt - 2])
        await _fail_restore(job_store, follow_up)
    await _age_restore_failure(job_pool, RESTORE_RETRY_DELAYS_S[INVALID_REPORTS_OF_ONE_HOST - 2])
    old = _held(job)

    async with job_pool.acquire() as conn, conn.transaction():
        assert await authorize_superseded_removals(conn, "runner-a", [old], None) != []
        last_failure = asyncio.create_task(_fail_restore(job_store, follow_up))
        await asyncio.sleep(0.5)
        # The last restore failure cannot make the group lost mid-authorization.
        assert not last_failure.done()
        assert (await _state(job_pool))["state"] == "cold"
    await asyncio.wait_for(last_failure, 10)
    assert (await _state(job_pool))["state"] == "lost"
    assert await _authorize(job_store, "runner-a", old) != []


async def test_an_authorization_waits_for_a_group_becoming_lost(job_pool, job_store: Storage):
    job, _ = await _handed_over(job_pool, job_store)
    old = _held(job)

    async with job_pool.acquire() as conn, conn.transaction():
        await conn.execute("UPDATE agent_sandboxes SET state = 'lost' WHERE id = 'asbx_restore'")
        authorizing = asyncio.create_task(_authorize(job_store, "runner-a", old))
        await asyncio.sleep(0.5)
        assert not authorizing.done()
    assert await asyncio.wait_for(authorizing, 10) == []


async def _machine_of_runner_a(pool, store: Storage, monkeypatch):
    """A managed machine, acquired by the real worker, that ``runner-a`` ran on."""
    r = await rig(store, store.host_pool, monkeypatch)
    assert (await run_next(r))["state"] == "succeeded"
    allocation = await r.repo.get_allocation(r.op["allocation_id"])
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_runner_hosts SET compute_node_id = $1 WHERE host = 'runner-a'",
            allocation["hosts"][0]["compute_node_id"],
        )
        await conn.execute(
            "UPDATE agent_runner_hosts SET compute_node_id = NULL WHERE host = $1",
            allocation["hosts"][0]["host"],
        )
        # The node deploys the Host by that name, as a rotated node keeps its slot's.
        await conn.execute(
            "UPDATE agent_compute_allocations SET slot_host = 'runner-a' WHERE id = $1",
            allocation["id"],
        )
    return r, await r.repo.get_allocation(allocation["id"])


async def test_a_handed_over_group_without_a_restore_point_still_holds_its_machine(
    job_pool, job_store: Storage, monkeypatch
):
    await _covered(job_pool, job_store)
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    r, allocation = await _machine_of_runner_a(job_pool, job_store, monkeypatch)
    async with job_pool.acquire() as conn:
        await conn.execute("UPDATE agent_sandbox_checkpoints SET state = 'deleted'")

    impact = await r.repo.retirement_impact(allocation["id"])
    assert "retained_groups_present" in impact["blocked_reasons"]
    assert [g["id"] for g in impact["retained_groups"]] == ["asbx_restore"]


class _Machine:
    """Runs the shipped remote scripts as the node would: its files, its containers.

    Every absolute path a script names maps to ``root``, the deploy root
    (``/opt/cloud-agent``) included: the machine running the test is not the
    node, and a CI runner may hold that path itself. Any absolute path a script
    reads through ``Path``, such as ``/proc`` or ``/etc``, resolves under
    ``root`` too; one already under ``root`` is never mapped twice. Docker
    answers from ``docker``.
    """

    def __init__(self, root: Path, monkeypatch, docker: Docker | None = None) -> None:
        self.root = root
        self.monkeypatch = monkeypatch
        self.docker = docker or Docker()

    async def run(self, connection, script: str, *, stdin=None, timeout: float = 30) -> str:
        argv = shlex.split(script)
        assert argv[:4] == ["sudo", "-n", "python3", "-c"]
        original_path = pathlib.Path

        def isolated_path(value):
            value = str(value)
            if not value.startswith("/") or original_path(value).is_relative_to(self.root):
                return original_path(value)
            return self.root / value.lstrip("/")

        output = io.StringIO()
        with self.monkeypatch.context() as local, contextlib.redirect_stdout(output):
            local.setattr("sys.argv", ["remote", argv[5]])
            local.setattr("sys.stdin", io.StringIO((stdin or b"").decode()))
            local.setattr("shutil.which", lambda command: "/usr/bin/docker")
            local.setattr("subprocess.check_output", self.docker.check_output)
            local.setattr("subprocess.check_call", self.docker.check_call)
            local.setattr("pathlib.Path", isolated_path)
            with contextlib.suppress(SystemExit):
                exec(argv[4], {})
        return output.getvalue()


def _host_manager(group: dict, archives: Path) -> tuple[_Manager, SandboxDeletionBackupService]:
    """``runner-a``'s Sandbox Manager, still holding the group's stopped container."""
    spec = ChatSandboxSpec(
        thread_id=group["origin_thread_id"],
        sandbox_id=group["sandbox_id"],
        generation=group["generation"],
        runtime_id="claude-code",
    )
    manager = _Manager(spec)
    manager.current = replace(manager.current, container_id=group["container_id"])
    supervisor = hooked_supervisor(manager)
    supervisor.register_manifest(
        spec,
        [
            SharedMemberManifest(
                thread_id=group["origin_thread_id"],
                native_session_id="native-restore",
                resident_slot_id=0,
            )
        ],
        expected_container_id=group["container_id"],
    )
    return manager, SandboxDeletionBackupService(supervisor, state_dir=archives)


async def _recorded_receipt(pool) -> SandboxCheckpointReceipt:
    """The receipt runner-a kept of the checkpoint the control plane recorded from it."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT * FROM agent_sandbox_checkpoints WHERE sandbox_id = 'asbx_restore'"
        )
    assert row is not None
    return SandboxCheckpointReceipt.from_dict(
        {
            **dict(row),
            "checkpoint_id": row["id"],
            "version_id": row["object_version_id"],
            "created_at": row["captured_at"].isoformat(),
            "members": json.loads(row["members"]),
            "durations_ms": json.loads(row["durations_ms"]),
        }
    )


@pytest.mark.parametrize("answer_lost", [False, True])
async def test_a_release_removes_what_a_group_never_resumed_left_behind(
    job_pool, job_store: Storage, monkeypatch, tmp_path, answer_lost: bool
):
    """From the hand-over to the released machine, with no chat ever written to again.

    The Host's own discard removes the container and writes its receipts, next
    to the receipt of the checkpoint the group moved by; the shipped machine
    inventory then reads that state. With ``answer_lost`` the Host removes the
    container but its answer never arrives: the next pass lists nothing, and
    confirms the removal anyway.
    """
    job, _ = await _covered(job_pool, job_store)
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    assert (await _state(job_pool))["state"] == "cold"
    r, allocation = await _machine_of_runner_a(job_pool, job_store, monkeypatch)
    impact = await r.repo.retirement_impact(allocation["id"])
    assert "retained_groups_present" not in impact["blocked_reasons"], impact

    old = {**_held(job), "running": False}
    held = {"runner-a": [old]}
    archives = tmp_path / "machine/var/lib/cloud-agent/runner-a/sandbox-archives"
    (archives.parent / "credential").parent.mkdir(parents=True)
    (archives.parent / "credential").write_text("persisted enrollment")
    SandboxCheckpointStore(archives / "checkpoints").save(await _recorded_receipt(job_pool))
    manager, service = _host_manager(old, archives)
    # Its runner, refused since the Host was removed, keeps being restarted
    # and has left one of its self-test sandboxes behind.
    namespace = allocation.get("slot_namespace") or default_namespace(allocation["nodes"][0]["id"])
    docker = Docker(
        host_service("runner", namespace, "runner"),
        host_service("sandbox-manager", namespace, "sandbox-manager"),
        probe("self-test", namespace),
    )
    machine = SshHostBootstrap(
        transport=_Machine(tmp_path / "machine", monkeypatch, docker), resolver=AsyncMock()
    )
    r.bootstrap.quiesce = machine.quiesce
    r.bootstrap.inventory = machine.inventory

    def listing(host: str) -> dict:
        return {"sandboxes": [listed_sandbox(**row) for row in held.get(host, [])]}

    lost = [answer_lost]

    async def discard(asked: Asked) -> dict:
        discarding = asked.request
        receipt = service.discard(
            ArchiveIdentity(
                asked.path["thread_id"],
                discarding.request_id,
                discarding.generation,
                discarding.expected_container_id,
                "",
            ),
            sandbox_id=discarding.sandbox_id,
        )
        held["runner-a"] = []
        if lost and lost.pop():
            raise SandboxManagerError(0, "no answer")
        return receipt

    managers: dict[str, OwningHost] = {}

    def manager_for(host: dict) -> OwningHost:
        return managers.setdefault(
            host["host"],
            OwningHost(
                listing=AsyncMock(side_effect=lambda _asked: listing(host["host"])),
                discard=AsyncMock(side_effect=discard),
            ),
        )

    monkeypatch.setattr(
        "cloud_agent.application.compute.compute_retirement.sandbox_manager_for_host", manager_for
    )

    async def release(ref, intent):
        gone = r.observation.model_copy(
            update={"state": "terminated", "raw_state": "terminated", "nodes": ()}
        )
        return ProviderReceipt(outcome="confirmed", resource=ref, observation=gone)

    r.provider.release.side_effect = release
    await r.repo.create_operation(
        request_id="retire",
        fingerprint="retire",
        kind="retire",
        allocation_id=allocation["id"],
        parameters={},
        requested_by="admin",
    )
    retired = await run_next(r)
    if answer_lost:
        assert retired["state"] == "waiting", retired
        async with job_pool.acquire() as conn:
            assert await conn.fetchval(
                "SELECT removed_at IS NULL FROM agent_superseded_container_removals"
            )
            await conn.execute(
                "UPDATE agent_compute_operations SET next_attempt_at = NOW() WHERE id = $1",
                retired["id"],
            )
        retired = await run_next(r)

    assert retired["state"] == "succeeded", retired
    assert retired["result"]["superseded_removed"] == 1
    assert retired["result"]["inventory"][0]["complete"] is True
    # The runner stays stopped; only the sandbox manager is still up.
    assert {name: c["running"] for name, c in docker.containers.items()} == {
        "runner": False,
        "sandbox-manager": True,
    }
    assert (await r.repo.get_allocation(allocation["id"]))["release_committed_at"]
    r.provider.release.assert_awaited_once()
    sent = [
        call.args[0].request.model_dump() for call in managers["runner-a"].discard.await_args_list
    ]
    assert sent == [
        {
            "request_id": superseded_removal_request_id("runner-a", old),
            "generation": 1,
            "expected_container_id": "container-aa",
            "sandbox_id": "asbx_restore",
        }
    ] * (2 if answer_lost else 1)
    assert manager.removals == 1
    assert sorted(path.name for path in archives.rglob("*.json")) == [
        hashlib.sha256(b"asbx_restore").hexdigest() + ".json",
        "discard.json",
        "discarded.json",
    ]
    async with job_pool.acquire() as conn:
        assert await conn.fetchval(
            "SELECT removed_at IS NOT NULL FROM agent_superseded_container_removals"
        )
        assert not await conn.fetchval(
            "SELECT count(*) FROM agent_jobs WHERE id <> $1 AND thread_id = $2",
            job["id"],
            job["thread_id"],
        )
    # Still cold: its next turn restores it from the checkpoint, elsewhere.
    assert (await _state(job_pool))["state"] == "cold"


async def test_a_release_refuses_a_node_whose_deploy_root_holds_something_else(
    job_pool, job_store: Storage, monkeypatch, tmp_path
):
    """The node's own deploy root, not the test machine's, decides; and nothing is released."""
    await _covered(job_pool, job_store)
    assert await job_store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    r, allocation = await _machine_of_runner_a(job_pool, job_store, monkeypatch)
    # The rig profile's deploy root, on the node, holds a file without the identity marker.
    stray = tmp_path / "machine/opt/cloud-agent/stray"
    stray.parent.mkdir(parents=True)
    stray.write_text("another deployment")
    machine = SshHostBootstrap(
        transport=_Machine(tmp_path / "machine", monkeypatch), resolver=AsyncMock()
    )
    r.bootstrap.quiesce = machine.quiesce
    r.bootstrap.inventory = machine.inventory
    await r.repo.create_operation(
        request_id="retire",
        fingerprint="retire",
        kind="retire",
        allocation_id=allocation["id"],
        parameters={},
        requested_by="admin",
    )
    retired = await run_next(r)
    r.provider.release.assert_not_awaited()
    assert not (await r.repo.get_allocation(allocation["id"]))["release_committed_at"]
    assert retired["state"] == "blocked", retired
    assert [reason["code"] for reason in retired["result"]["blocked_reasons"]] == [
        "deployment_identity_conflict"
    ]
