"""Why queued turns are not starting reaches the owner waiting and the admin (#1532)."""

from __future__ import annotations

import asyncio
import inspect
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI
from tests.support.owners import SESSIONS, use_session_secret
from tests.support.storage import partial_storage
from tests.unit.test_turn_wait import ITS_OWN, LATER_TURN

from cloud_agent.api import queue_status
from cloud_agent.api.deps import get_owner_directory, get_storage, verify_admin_access
from cloud_agent.application.turns import turn_wait
from cloud_agent.deployment import operational_health as health
from cloud_agent.domain.agent_access import AgentAccess
from cloud_agent.domain.turn_endings import Tries, wait_before_retry
from cloud_agent.tokens import ENV_SIGNING_SECRET
from cloud_agent_host.service.host_runtime import HANDOVER_TIMEOUT_S
from cloud_agent_host.service.host_service import run_forever
from cloud_agent_host.session_lifecycle import CONFLICT_WAIT_S
from cloud_agent_host.turn.acquire_retry import ACQUIRE_RETRY_BUDGET_S
from cloud_agent_shared.shared_protocol import DISK_FULL_RELEASE_REASON

OWNER_PATH = "/v1/agent/queue-status"
ADMIN_PATH = "/admin/agent/queue-status"

_STARTING = {
    "stalled": None,
    "at_running_turn_cap": False,
    "waits_for_server_update": False,
    "waits_for_removed_server": False,
    "waits_for_disk_space": False,
    "waits_for_sandbox_storage": False,
    "waits_for_server_slot": False,
    "sandbox_restore_failed": False,
}


@pytest.fixture()
def app(monkeypatch):
    use_session_secret(monkeypatch)
    monkeypatch.setenv(ENV_SIGNING_SECRET, "a-signing-key-only-this-test-uses")
    application = FastAPI()
    application.include_router(queue_status.router)
    gateway = AsyncMock()
    gateway.agent_access.side_effect = lambda owner: AgentAccess(
        allowed=True, permissions=["agent.use"]
    )
    host_pool = SimpleNamespace(
        queue_health=AsyncMock(return_value={"queued": 0, "unavailable": 0, "running": 1}),
        waits_for_sandbox_storage=AsyncMock(return_value=True),
        hosts_waited_for=AsyncMock(return_value=[]),
        waits_for_removed_host=AsyncMock(return_value=False),
        removed_hosts_waited_for=AsyncMock(return_value=["runner-a"]),
    )
    at_cap = AsyncMock(return_value=False)
    owns_job = AsyncMock(return_value=True)
    release_reason = AsyncMock(return_value=None)
    restore_failed = AsyncMock(return_value=False)
    saved = {"turns.max_running_per_user": 0}
    monkeypatch.setattr(queue_status, "integer_setting", saved.__getitem__)
    exceptions = Mock(return_value=False)
    monkeypatch.setattr(queue_status, "running_turn_exceptions_may_exist", exceptions)
    reader = health.QueueStatusReader()
    application.dependency_overrides[get_owner_directory] = lambda: gateway
    application.dependency_overrides[get_storage] = lambda: SimpleNamespace(
        local_accounts=SESSIONS,
        host_pool=host_pool,
        conversation_queries=SimpleNamespace(
            at_running_turn_cap=at_cap,
            owns_job=owns_job,
            last_release_reason=release_reason,
            sandbox_restore_failed=restore_failed,
        ),
    )
    application.dependency_overrides[queue_status.get_queue_status_reader] = lambda: reader
    application.dependency_overrides[verify_admin_access] = lambda: "admin-1"
    application.state.host_pool = host_pool
    application.state.at_cap = at_cap
    application.state.owns_job = owns_job
    application.state.release_reason = release_reason
    application.state.restore_failed = restore_failed
    application.state.exceptions = exceptions
    application.state.saved = saved
    return application


async def _get(
    app: FastAPI, path: str, *, signed_in: bool = True, owner: str = "owner-1"
) -> httpx.Response:
    headers = {"Authorization": f"Bearer {SESSIONS.sign_in(owner)}"} if signed_in else {}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://agent.example"
    ) as http:
        return await http.get(path, headers=headers)


async def test_owner_reads_null_while_turns_start_and_never_a_cached_answer(app):
    read = await _get(app, OWNER_PATH)
    assert read.status_code == 200
    assert read.headers["cache-control"] == "no-store"
    assert read.json() == _STARTING
    assert (await _get(app, OWNER_PATH, signed_in=False)).status_code == 401


async def test_an_empty_signing_key_is_named_to_the_admin_only(app, monkeypatch):
    monkeypatch.delenv(ENV_SIGNING_SECRET)
    # Said even while the queue cannot be read.
    app.state.host_pool.queue_health.side_effect = RuntimeError("database down")
    assert (await _get(app, OWNER_PATH)).json() == {
        "stalled": "execution_unconfigured",
        "at_running_turn_cap": False,
        "waits_for_server_update": False,
        "waits_for_removed_server": False,
        "waits_for_disk_space": False,
        "waits_for_sandbox_storage": False,
        "waits_for_server_slot": False,
        "sandbox_restore_failed": False,
    }
    admin = (await _get(app, ADMIN_PATH)).json()
    assert admin["alarm"] == "execution_unconfigured"
    assert admin["queue"]["control_signing_key_missing"] == 1


async def test_a_failed_read_is_no_outage_to_the_owner_but_is_one_to_the_admin(app):
    app.state.host_pool.queue_health.side_effect = RuntimeError("database down")
    assert (await _get(app, OWNER_PATH)).json() == _STARTING
    admin = await _get(app, ADMIN_PATH)
    assert admin.headers["cache-control"] == "no-store"
    assert admin.json()["alarm"] == "queue_health_unavailable"
    assert admin.json()["queue"] == {}


async def test_admin_reads_the_counts_the_alarm_was_decided_from(app):
    app.state.host_pool.queue_health.return_value = {"queued": 2, "unavailable": 0, "running": 0}
    body = (await _get(app, ADMIN_PATH)).json()
    assert body["alarm"] == "queue_not_starting"
    assert body["queue"] == {"queued": 2, "unavailable": 0, "running": 0}
    assert body["checked_at"]


async def test_readers_within_the_ttl_share_one_look(app):
    for _ in range(3):
        await _get(app, OWNER_PATH)
    await _get(app, ADMIN_PATH)
    assert app.state.host_pool.queue_health.await_count == 1


async def test_a_look_older_than_the_ttl_is_taken_again(monkeypatch):
    monkeypatch.setenv(ENV_SIGNING_SECRET, "a-signing-key-only-this-test-uses")
    hosts = SimpleNamespace(
        queue_health=AsyncMock(
            side_effect=[
                {"queued": 1, "unavailable": 1, "running": 0},
                {"queued": 0, "unavailable": 0, "running": 0},
            ]
        )
    )
    store = partial_storage(host_pool=hosts)
    reader = health.QueueStatusReader(ttl_seconds=0)
    assert (await reader.status(store)).alarm == "queued_without_host"
    assert (await reader.status(store)).alarm == ""


async def test_an_owner_at_the_cap_is_told_so_and_another_owner_is_not(app):
    app.state.saved["turns.max_running_per_user"] = 2
    running = {"owner-1": 2, "owner-2": 1}
    app.state.at_cap.side_effect = lambda *, user_id, default_cap, except_job_id: (
        running[user_id] >= default_cap
    )

    # Both orders, inside one look's TTL: neither owner reads the other's answer.
    for owner in ("owner-1", "owner-2", "owner-1"):
        assert (await _get(app, OWNER_PATH, owner=owner)).json() == {
            "stalled": None,
            "at_running_turn_cap": owner == "owner-1",
            "waits_for_server_update": False,
            "waits_for_removed_server": False,
            "waits_for_disk_space": False,
            "waits_for_sandbox_storage": False,
            "waits_for_server_slot": False,
            "sandbox_restore_failed": False,
        }
    assert app.state.host_pool.queue_health.await_count == 1

    running["owner-1"] = 1
    assert (await _get(app, OWNER_PATH)).json()["at_running_turn_cap"] is False


async def test_without_a_cap_nothing_is_counted(app):
    app.state.at_cap.return_value = True
    assert (await _get(app, OWNER_PATH)).json()["at_running_turn_cap"] is False
    app.state.at_cap.assert_not_awaited()


async def test_an_accounts_own_cap_is_answered_like_the_deployments(app):
    """Without a cap for everyone, too, and with nothing to tell the two apart."""
    app.state.at_cap.return_value = True
    app.state.exceptions.return_value = True
    own = (await _get(app, OWNER_PATH)).json()
    app.state.at_cap.assert_awaited_once_with(user_id="owner-1", default_cap=0, except_job_id=None)

    app.state.exceptions.return_value = False
    app.state.saved["turns.max_running_per_user"] = 1
    assert (await _get(app, OWNER_PATH)).json() == own
    assert own == {**_STARTING, "at_running_turn_cap": True}


async def test_a_stall_of_the_deployment_is_the_reason_given_at_the_cap(app):
    app.state.saved["turns.max_running_per_user"] = 1
    app.state.at_cap.return_value = True
    app.state.host_pool.queue_health.return_value = {"queued": 1, "unavailable": 1, "running": 1}
    assert (await _get(app, OWNER_PATH)).json() == {
        "stalled": "queued_without_host",
        "at_running_turn_cap": False,
        "waits_for_server_update": False,
        "waits_for_removed_server": False,
        "waits_for_disk_space": False,
        "waits_for_sandbox_storage": False,
        "waits_for_server_slot": False,
        "sandbox_restore_failed": False,
    }
    app.state.at_cap.assert_not_awaited()


async def test_a_failed_count_says_nothing(app):
    app.state.saved["turns.max_running_per_user"] = 1
    app.state.at_cap.side_effect = RuntimeError("database down")
    read = await _get(app, OWNER_PATH)
    assert read.status_code == 200
    assert read.json() == _STARTING


async def test_the_turn_asked_about_is_left_out_of_the_callers_own_count(app):
    """A host may have taken it already; it does not wait for itself."""
    app.state.saved["turns.max_running_per_user"] = 1
    running = {"ajob_mine"}
    app.state.at_cap.side_effect = lambda *, user_id, default_cap, except_job_id: (
        len(running - {except_job_id}) >= default_cap
    )
    path = f"{OWNER_PATH}?job_id=ajob_mine"
    assert (await _get(app, path)).json()["at_running_turn_cap"] is False
    running.add("ajob_other")
    assert (await _get(app, path)).json()["at_running_turn_cap"] is True
    app.state.at_cap.assert_awaited_with(
        user_id="owner-1", default_cap=1, except_job_id="ajob_mine"
    )
    assert app.state.at_cap.await_count == 2


async def test_a_turn_handed_back_for_disk_space_says_so_and_another_turn_does_not(app):
    reasons = {("ajob_1", "owner-1"): "sandbox_disk_full", ("ajob_2", "owner-1"): "sandbox_busy"}
    app.state.release_reason.side_effect = lambda *, job_id, user_id, max_age_s: reasons.get(
        (job_id, user_id)
    )

    async def waits(job_id: str, owner: str) -> bool:
        answer = await _get(app, f"{OWNER_PATH}?job_id={job_id}", owner=owner)
        return answer.json()["waits_for_disk_space"]

    assert await waits("ajob_1", "owner-1") is True
    assert await waits("ajob_2", "owner-1") is False
    assert await waits("ajob_1", "owner-2") is False


@pytest.mark.parametrize(("age_s", "waits"), [(140, True), (160, False)])
async def test_a_turn_handed_back_long_ago_waits_for_the_cap_alone(app, age_s, waits):
    app.state.saved["turns.max_running_per_user"] = 1
    app.state.at_cap.return_value = True
    app.state.release_reason.side_effect = lambda *, job_id, user_id, max_age_s: (
        "sandbox_disk_full" if age_s <= max_age_s else None
    )
    assert (await _get(app, f"{OWNER_PATH}?job_id=ajob_1")).json() == {
        "stalled": None,
        "at_running_turn_cap": True,
        "waits_for_server_update": False,
        "waits_for_removed_server": False,
        "waits_for_disk_space": waits,
        "waits_for_sandbox_storage": False,
        "waits_for_server_slot": False,
        "sandbox_restore_failed": False,
    }


def test_the_reason_lasts_until_a_host_that_takes_the_turn_hands_it_back_again():
    asks_every_s = inspect.signature(run_forever).parameters["tick_s"].default
    longest = (
        wait_before_retry(DISK_FULL_RELEASE_REASON, Tries(attempt_no=1))
        + asks_every_s
        + HANDOVER_TIMEOUT_S
        + CONFLICT_WAIT_S
        + ACQUIRE_RETRY_BUDGET_S
    )
    assert longest == 135
    assert longest < queue_status.DISK_FULL_REASON_MAX_AGE_S < longest + 30


async def test_the_disk_is_not_asked_about_without_a_turn(app):
    app.state.release_reason.return_value = "sandbox_disk_full"
    assert (await _get(app, OWNER_PATH)).json() == _STARTING
    app.state.release_reason.assert_not_awaited()


async def test_a_stall_of_the_deployment_is_the_reason_given_with_a_full_disk(app):
    app.state.release_reason.return_value = "sandbox_disk_full"
    app.state.host_pool.queue_health.return_value = {"queued": 1, "unavailable": 1, "running": 0}
    stalled = (await _get(app, f"{OWNER_PATH}?job_id=ajob_1")).json()
    assert stalled == {**_STARTING, "stalled": "queued_without_host"}
    app.state.release_reason.assert_not_awaited()


async def test_a_failed_read_of_the_release_says_nothing(app):
    app.state.release_reason.side_effect = RuntimeError("database down")
    assert (await _get(app, f"{OWNER_PATH}?job_id=ajob_1")).json() == _STARTING


async def test_a_turn_whose_sandbox_could_not_be_restored_says_so(app):
    app.state.restore_failed.return_value = True
    asked = (await _get(app, f"{OWNER_PATH}?job_id=ajob_1")).json()
    assert asked == {**_STARTING, "sandbox_restore_failed": True}
    app.state.restore_failed.assert_awaited_once_with(job_id="ajob_1", user_id="owner-1")
    # Not without a turn to ask about, and nothing when the read fails.
    assert (await _get(app, OWNER_PATH)).json() == _STARTING
    app.state.restore_failed.side_effect = RuntimeError("database down")
    assert (await _get(app, f"{OWNER_PATH}?job_id=ajob_1")).json() == _STARTING


_LOW_STORAGE = {"queued": 1, "unavailable": 0, "storage_low": 1, "running": 1}


async def test_a_turn_no_server_has_storage_for_says_so(app):
    app.state.host_pool.queue_health.return_value = _LOW_STORAGE
    asked = (await _get(app, f"{OWNER_PATH}?job_id=ajob_1")).json()
    assert asked == {**_STARTING, "waits_for_sandbox_storage": True}
    app.state.host_pool.waits_for_sandbox_storage.assert_awaited_once_with(
        job_id="ajob_1", user_id="owner-1", expected_deployment_sha=""
    )
    assert (await _get(app, ADMIN_PATH)).json()["alarm"] == "queued_without_storage"
    # A turn whose sandbox is on a server waits for that server's slots.
    app.state.host_pool.waits_for_sandbox_storage.return_value = False
    assert (await _get(app, f"{OWNER_PATH}?job_id=ajob_1")).json() == _STARTING
    # Nor when the read fails, or without a turn to ask about.
    app.state.host_pool.waits_for_sandbox_storage.side_effect = RuntimeError("database down")
    assert (await _get(app, f"{OWNER_PATH}?job_id=ajob_1")).json() == _STARTING
    assert (await _get(app, OWNER_PATH)).json() == _STARTING


async def test_an_owner_at_the_cap_waits_for_their_own_turns_and_not_for_storage(app):
    app.state.host_pool.queue_health.return_value = _LOW_STORAGE
    app.state.saved["turns.max_running_per_user"] = 2
    app.state.at_cap.return_value = True
    asked = (await _get(app, f"{OWNER_PATH}?job_id=ajob_1")).json()
    assert asked == {**_STARTING, "at_running_turn_cap": True}


async def test_storage_is_not_asked_about_while_a_server_has_room(app):
    assert (await _get(app, f"{OWNER_PATH}?job_id=ajob_1")).json() == _STARTING
    app.state.host_pool.waits_for_sandbox_storage.assert_not_awaited()


async def test_a_turn_whose_server_takes_none_until_its_update_says_so(app, monkeypatch):
    host = {"host": "runner-a", "sandbox_manager_url": "http://sandbox-manager-a:8092"}
    app.state.host_pool.hosts_waited_for.return_value = [host]
    refuses = Mock(return_value=True)
    monkeypatch.setattr(queue_status, "lately_refused_our_credential", refuses)
    asked = f"{OWNER_PATH}?job_id=ajob_1"

    assert (await _get(app, asked)).json() == {**_STARTING, "waits_for_server_update": True}
    refuses.assert_called_once_with(host)
    app.state.host_pool.hosts_waited_for.assert_awaited_with(job_id="ajob_1")
    assert (await _get(app, OWNER_PATH)).json()["waits_for_server_update"] is False

    app.state.owns_job.return_value = False
    assert (await _get(app, asked)).json()["waits_for_server_update"] is False
    refuses.assert_called_once()


async def test_a_turn_whose_own_server_is_full_says_so_without_naming_it(app, monkeypatch):
    pool = app.state.host_pool
    full = replace(ITS_OWN, slots_used=4, slots=4)
    turn = replace(LATER_TURN, user_id="owner-1", sandbox_id="asbx_1", servers=[full])
    pool.hosts_waited_for.return_value = [{"host": full.host}]
    pool.waiting_turn = AsyncMock(return_value=turn)
    monkeypatch.setattr(turn_wait, "integer_setting", lambda _key: 0)
    asked = f"{OWNER_PATH}?job_id=ajob_1"

    assert (await _get(app, asked)).json() == {**_STARTING, "waits_for_server_slot": True}
    # Not once it has a free slot, of another owner's turn, or when the read fails.
    pool.waiting_turn.return_value = replace(turn, servers=[replace(full, slots_used=3)])
    assert (await _get(app, asked)).json() == _STARTING
    pool.waiting_turn.return_value = replace(turn, user_id="owner-2")
    assert (await _get(app, asked)).json() == _STARTING
    pool.waiting_turn.side_effect = RuntimeError("database down")
    assert (await _get(app, asked)).json() == _STARTING


async def test_a_full_server_is_asked_about_only_where_it_would_be_the_reason(app, monkeypatch):
    pool = app.state.host_pool
    pool.waiting_turn = AsyncMock()
    asked = f"{OWNER_PATH}?job_id=ajob_1"
    # Several servers may take the turn.
    assert (await _get(app, asked)).json() == _STARTING

    pool.hosts_waited_for.return_value = [{"host": "runner-a"}]
    with monkeypatch.context() as patch:
        patch.setattr(queue_status, "lately_refused_our_credential", lambda _host: True)
        assert (await _get(app, asked)).json() == {**_STARTING, "waits_for_server_update": True}
    app.state.saved["turns.max_running_per_user"] = 1
    app.state.at_cap.return_value = True
    assert (await _get(app, asked)).json() == {**_STARTING, "at_running_turn_cap": True}
    pool.waiting_turn.assert_not_awaited()


async def test_the_update_is_said_also_while_no_turn_starts_anywhere(app, monkeypatch):
    app.state.host_pool.queue_health.return_value = {"queued": 1, "unavailable": 0, "running": 0}
    app.state.host_pool.hosts_waited_for.return_value = [{"host": "runner-a"}]
    monkeypatch.setattr(queue_status, "lately_refused_our_credential", lambda _host: True)

    body = (await _get(app, f"{OWNER_PATH}?job_id=ajob_1")).json()

    assert body["stalled"] == "queue_not_starting"
    assert body["waits_for_server_update"] is True


async def test_the_admin_reads_which_servers_turns_wait_for_while_others_run(app, monkeypatch):
    """No reader waits for a server: the first look asks, and the next one has the answer."""

    async def counted(*, refusing_hosts: tuple[str, ...], **_policy: Any) -> dict[str, int]:
        counts = {"queued": 3, "unavailable": 0, "running": 4}
        return {**counts, "update_outstanding": 2 * len(refusing_hosts)}

    app.state.host_pool.queue_health.side_effect = counted
    app.state.host_pool.hosts_waited_for.return_value = [{"host": "runner-a"}, {"host": "runner-b"}]
    answered = asyncio.Event()

    async def refuses(host: dict[str, Any]) -> bool:
        await answered.wait()
        return host["host"] == "runner-a"

    monkeypatch.setattr(health, "refuses_our_credential", refuses)

    async with asyncio.timeout(5):
        first = (await _get(app, ADMIN_PATH)).json()
    assert (first["alarm"], first["servers_to_update"]) == ("", [])
    answered.set()
    await asyncio.sleep(0.05)

    body = (await _get(app, ADMIN_PATH)).json()
    assert body["alarm"] == "queued_for_server_update"
    assert body["queue"]["update_outstanding"] == 2
    assert body["servers_to_update"] == ["runner-a"]
    # Turns start elsewhere, so other owners are told nothing.
    assert (await _get(app, OWNER_PATH)).json() == _STARTING


async def test_the_alarm_is_decided_without_the_servers_when_they_cannot_be_read(app):
    app.state.host_pool.queue_health.return_value = {"queued": 1, "unavailable": 1, "running": 0}
    app.state.host_pool.hosts_waited_for.side_effect = RuntimeError("database down")

    body = (await _get(app, ADMIN_PATH)).json()

    assert (body["alarm"], body["servers_to_update"]) == ("queued_without_host", [])


async def test_a_turn_of_a_removed_server_is_told_to_its_owner_and_alarms_after_the_others(app):
    app.state.host_pool.waits_for_removed_host.side_effect = lambda *, job_id, user_id: (
        (job_id, user_id) == ("ajob_1", "owner-1")
    )
    counts = {"queued": 0, "unavailable": 0, "running": 0, "host_removed": 1}
    app.state.host_pool.queue_health.return_value = counts

    assert (await _get(app, f"{OWNER_PATH}?job_id=ajob_1")).json() == {
        **_STARTING,
        "waits_for_removed_server": True,
    }
    other = await _get(app, f"{OWNER_PATH}?job_id=ajob_2", owner="owner-2")
    assert other.json() == _STARTING
    assert (await _get(app, OWNER_PATH)).json() == _STARTING
    assert (await _get(app, ADMIN_PATH)).json()["alarm"] == "queued_for_removed_host"
    assert health.queue_alarm({**counts, "restore_failing": 1}) == "sandbox_restore_failing"
    assert health.queue_alarm({**counts, "queued": 1}) == "queue_not_starting"


async def test_the_admin_reads_which_removed_servers_turns_wait_for(app):
    counts = {"queued": 0, "unavailable": 0, "running": 1}
    app.state.host_pool.queue_health.return_value = counts
    assert (await _get(app, ADMIN_PATH)).json()["removed_servers"] == []
    app.state.host_pool.removed_hosts_waited_for.assert_not_awaited()

    app.state.host_pool.queue_health.return_value = {**counts, "host_removed": 1}
    fresh = health.QueueStatusReader()
    app.dependency_overrides[queue_status.get_queue_status_reader] = lambda: fresh
    body = (await _get(app, ADMIN_PATH)).json()
    assert (body["alarm"], body["removed_servers"]) == ("queued_for_removed_host", ["runner-a"])
