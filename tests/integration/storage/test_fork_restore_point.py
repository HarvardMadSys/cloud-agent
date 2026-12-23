"""A Fork of a stopped chat keeps the chat's way to another host until its own host has answered.

A stopped chat leaves its host only through its restore point: a checkpoint that names the group's
current count of starts. The store and the Fork are the real ones; the sandbox manager is a
transport behind the real client.

The database is required (``-m dbtest``); a missing one fails, never skips.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from tests.integration.storage.test_host_move_out_store import _moving_out
from tests.integration.storage.test_sandbox_stop_receipts import _beat
from tests.support.follow_ups import append_follow_up
from tests.support.model_connections import OWNER_ID, use_test_cipher, verified_connection
from tests.support.sandbox_restores import (
    RESTORE_HOST,
    claim_on_host,
    covered,
    enrol_host,
    receipt,
    state,
)

from cloud_agent.application.session_fork import ForkHostFailed, fork_settled_turn
from cloud_agent.domain.errors import Refused
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _covered_chat(
    pool: Any, store: Storage, monkeypatch: pytest.MonkeyPatch
) -> tuple[dict[str, Any], dict[str, Any]]:
    """A stopped chat another host can take, whose model connection still serves it."""
    use_test_cipher(monkeypatch)
    connection = await verified_connection(store, OWNER_ID, models=("glm-5.1",))
    return await covered(pool, store, user_id=OWNER_ID, model_connection_id=connection["id"])


async def _fork(store: Storage, job: dict[str, Any]) -> None:
    settled = await store.conversation_queries.get_job(job["id"])
    assert settled is not None
    await fork_settled_turn(
        store,
        settled,
        job_id=job["id"],
        user_id=job["user_id"],
        idempotency_key="one",
        side_chat=False,
    )


def _route_to(monkeypatch: pytest.MonkeyPatch, answer: Any) -> None:
    """Send every request for the chat's host to ``answer``."""
    http = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    monkeypatch.setattr(
        sandbox_manager_routing,
        "_client_for",
        lambda _row: SandboxManagerClient("http://sandbox-manager", "secret", client=http),
    )


async def _expire_coordinator(pool: Any) -> None:
    """Let a repeated request take the Fork over from the one its host failed."""
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_session_forks "
            "SET coordinator_lease_expires_at = NOW() - interval '1 second'"
        )


def _forked(request: httpx.Request) -> httpx.Response:
    """The receipt of a host that made the child it was asked for."""
    asked = json.loads(request.content)
    return httpx.Response(
        200,
        json={
            "operation_id": asked["operation_id"],
            "sandbox_id": asked["sandbox_id"],
            "sandbox_generation": asked["generation"],
            "container_id": asked["expected_container_id"],
            "runtime_id": asked["runtime_id"],
            "runtime_version": asked["runtime_version"],
            "source_thread_id": request.url.path.split("/")[-2],
            "source_native_session_id": asked["source_native_session_id"],
            "target_thread_id": asked["target_thread_id"],
            "target_native_session_id": "native-child",
            "target_resident_slot_id": asked["target_slot_id"],
            "source_residency_generation": asked["source_launch"]["residency_generation"],
            "target_residency_generation": asked["target_launch"]["residency_generation"],
            "source_process_generation": 2,
            "target_process_generation": 1,
        },
    )


async def test_a_chat_forked_while_its_host_is_down_still_moves_to_another(
    job_pool: Any, job_store: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    job, _group = await _covered_chat(job_pool, job_store, monkeypatch)

    def down(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    _route_to(monkeypatch, down)

    with pytest.raises(Refused) as refused:
        await _fork(job_store, job)
    assert refused.value.type == "native_fork_failed"

    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_runner_hosts SET last_heartbeat_at = NOW() - interval '2 hours' "
            "WHERE host = 'runner-a'"
        )
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id=job["user_id"], prompt="continue"
    )
    assert follow_up is not None
    await enrol_host(job_store, "runner-b", RESTORE_HOST)
    claim = await claim_on_host(job_store, "runner-b", RESTORE_HOST)
    assert claim is not None, "no other host is given the chat's next message"
    assert claim["id"] == follow_up["id"]
    assert claim["thread_sandbox"]["restore"]["checkpoint_id"] == "c" * 32


async def test_only_the_run_a_fork_started_covers_its_chat_again(
    job_pool: Any, job_store: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The checkpoint from before it no longer holds what the container holds."""
    job, group = await _covered_chat(job_pool, job_store, monkeypatch)
    named: list[int] = []

    def fails_to_fork(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/fork"):
            named.append(json.loads(request.content)["start_seq"])
            return httpx.Response(502, json={"detail": "the CLI did not answer"})
        return httpx.Response(200, json={"ok": True})

    _route_to(monkeypatch, fails_to_fork)
    for _request in range(2):
        with pytest.raises(ForkHostFailed):
            await _fork(job_store, job)
        assert (await state(job_pool))["restore_checkpoint_id"] is None
        await _expire_coordinator(job_pool)

    assert named == [group["start_seq"] + 1, group["start_seq"] + 2]
    for start_seq, checkpoint_id in ((named[0], "d" * 32), (named[1], "e" * 32)):
        await job_store.sandbox.record_sandbox_checkpoint(
            host="runner-a",
            thread_id=job["thread_id"],
            checkpoint=receipt(group, job, checkpoint_id=checkpoint_id, start_seq=start_seq),
        )
    assert (await state(job_pool))["restore_checkpoint_id"] == "e" * 32


async def test_a_repeated_fork_outdates_the_checkpoint_of_the_first_requests_run(
    job_pool: Any, job_store: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The host repeats that checkpoint's receipt with the stop of the run the repeat started."""
    job, group = await _covered_chat(job_pool, job_store, monkeypatch)
    answers = [httpx.Response(502, json={"detail": "the CLI did not answer"}), None]

    def fails_once(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/fork"):
            return answers.pop(0) or _forked(request)
        return httpx.Response(200, json={"ok": True})

    _route_to(monkeypatch, fails_once)
    with pytest.raises(ForkHostFailed):
        await _fork(job_store, job)
    first_run = receipt(group, job, checkpoint_id="d" * 32, start_seq=group["start_seq"] + 1)
    await _beat(job_store, group, job, running=False, checkpoint=first_run)
    assert (await state(job_pool))["restore_checkpoint_id"] == "d" * 32

    await _expire_coordinator(job_pool)
    await _fork(job_store, job)
    await _moving_out(job_pool)
    stop = {"sandbox_id": group["sandbox_id"], "generation": group["generation"]}
    assert (
        await job_store.sandbox.request_move_out_stop(
            **stop, container_id="container-aa", actor_id="host-move-out"
        )
        == "accepted"
    )
    await _beat(job_store, group, job, running=False, checkpoint=first_run)

    stopped = await state(job_pool)
    assert (stopped["state"], stopped["restore_checkpoint_id"]) == ("stopped", None)
