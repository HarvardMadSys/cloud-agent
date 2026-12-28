"""A host that was not updated yet refuses the control plane's sandbox manager credential.

Its update waits for the turns it runs, so those must be able to end.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest
from tests.support.jobs import (  # noqa: F401 - shared pytest fixtures
    _api_key_secret,
    _attach_shared_workspace,
    _claim_body,
    _create_job,
    client,
    store,
)
from tests.support.stand_in_manager import stand_in_manager

from cloud_agent.api import kept_logins, worker
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.sandbox_manager.sandbox_manager_client import (
    SandboxManagerClient,
    SandboxManagerError,
)
from cloud_agent.workers.terminal_replay import ReplayCursor, _reconcile_settled_terminals

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator

    from httpx import AsyncClient
    from tests.support.fake_storage import FakeStorage

pytestmark = pytest.mark.asyncio

_UPDATING = "This server is being updated. Try again in a few minutes."
_HOST = "runner-test"
_BEFORE = "the-credential-of-before-the-update"


@pytest.fixture()
def old_host() -> Iterator[str]:
    """The address of a manager that has another credential than the control plane sends."""
    with stand_in_manager(_BEFORE) as url:
        yield url


@pytest.fixture(autouse=True)
async def _own_connections() -> AsyncIterator[None]:
    yield
    await sandbox_manager_routing.close_sandbox_manager_clients()


@pytest.fixture()
async def running(
    client: AsyncClient,  # noqa: F811
    store: FakeStorage,  # noqa: F811
    old_host: str,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[str, dict[str, str]]:
    """A turn that runs on the old host: its job id and its worker's authorization."""
    host = {"host": _HOST, "sandbox_manager_url": old_host}
    monkeypatch.setattr(store, "host_for_attempt", AsyncMock(return_value=host))
    monkeypatch.setattr(store, "host_for_job", AsyncMock(return_value=host))
    job_id = await _create_job(client)
    claim = (await client.post("/v1/agent/worker/claim", json=_claim_body())).json()
    thread_id = _attach_shared_workspace(store, job_id)
    store.jobs[job_id]["thread_sandbox"].update(
        state="running",
        runtime_id="claude",
        resident_slot_capacity=1,
        memory_limit="1g",
        cpu_limit="1",
        disk_limit_mib=1024,
        stop_timeout_seconds=30,
        group_members=[{"thread_id": thread_id, "resident_slot_id": 0}],
    )
    return job_id, {"Authorization": f"Bearer {claim['worker_token']}"}


@pytest.mark.parametrize("state", ["succeeded", "failed", "cancelled"])
async def test_a_turn_ends_as_its_runner_says_and_leaves_its_terminals_to_the_replay(
    client: AsyncClient,  # noqa: F811
    store: FakeStorage,  # noqa: F811
    running: tuple[str, dict[str, str]],
    state: str,
) -> None:
    job_id, auth = running

    response = await client.post(
        f"/v1/agent/worker/jobs/{job_id}/finish", json={"state": state}, headers=auth
    )

    assert response.status_code == 200, response.text
    assert store.jobs[job_id]["state"] == state
    assert store.jobs[job_id]["terminal_resume_pending"] is True


async def test_a_refused_credential_does_not_end_a_turn_whose_lease_is_gone(
    client: AsyncClient,  # noqa: F811
    store: FakeStorage,  # noqa: F811
    running: tuple[str, dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job_id, auth = running
    monkeypatch.setattr(store, "transition", AsyncMock(return_value=False))

    response = await client.post(
        f"/v1/agent/worker/jobs/{job_id}/finish", json={"state": "succeeded"}, headers=auth
    )

    assert response.status_code == 409
    assert store.jobs[job_id]["state"] == "running"


@pytest.mark.parametrize(
    "failure",
    [
        SandboxManagerError(503, "busy"),
        SandboxManagerError(503, "The live workspace is unavailable.", answered=False),
    ],
    ids=["answered", "unanswered"],
)
async def test_any_other_failed_resume_keeps_the_turn_running_and_suspends_again(
    client: AsyncClient,  # noqa: F811
    store: FakeStorage,  # noqa: F811
    running: tuple[str, dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    failure: SandboxManagerError,
) -> None:
    job_id, auth = running
    manager = SimpleNamespace(
        resume_terminals=AsyncMock(side_effect=failure), suspend_terminals=AsyncMock()
    )
    monkeypatch.setattr(worker, "_worker_sandbox_manager", AsyncMock(return_value=manager))

    response = await client.post(
        f"/v1/agent/worker/jobs/{job_id}/finish", json={"state": "succeeded"}, headers=auth
    )

    assert response.status_code == 503
    assert store.jobs[job_id]["state"] == "running"
    manager.suspend_terminals.assert_awaited_once_with(
        store.jobs[job_id]["thread_id"], job_id=job_id
    )


@pytest.mark.parametrize(
    ("step", "body"),
    [("suspend", {"phase": "workspace_preparing"}), ("resume", None)],
)
async def test_a_turn_that_has_not_started_is_told_to_ask_again(
    client: AsyncClient,  # noqa: F811
    store: FakeStorage,  # noqa: F811
    running: tuple[str, dict[str, str]],
    step: str,
    body: dict[str, str] | None,
) -> None:
    """A runner repeats a 503 and then hands the turn back to the queue, where it waits."""
    job_id, auth = running

    response = await client.post(
        f"/v1/agent/worker/jobs/{job_id}/terminals/{step}", json=body, headers=auth
    )

    assert response.status_code == 503
    assert response.json()["detail"]["error"]["message"] == _UPDATING
    assert store.jobs[job_id]["state"] == "running"


@pytest.mark.parametrize(
    ("status", "body", "refused"),
    [
        (401, {"detail": "invalid sandbox manager credential"}, True),
        # A proxy between the two answers so, and not the manager.
        (401, {"detail": "Unauthorized"}, False),
        (401, None, False),
        (403, {"detail": "Forbidden"}, False),
        (403, {"detail": "invalid sandbox manager credential"}, False),
    ],
)
async def test_only_the_managers_own_words_are_a_refused_credential(
    status: int, body: dict[str, str] | None, refused: bool
) -> None:
    error = SandboxManagerClient._response_error(status, json.dumps(body).encode())

    assert error.credential_refused is refused
    assert (error.message == _UPDATING) is refused


async def test_an_owner_reads_that_the_server_is_being_updated(
    client: AsyncClient,  # noqa: F811
    running: tuple[str, dict[str, str]],
) -> None:
    job_id, _auth = running

    response = await client.get(f"/v1/agent/jobs/{job_id}/terminals")

    assert response.status_code == 503
    assert response.json()["detail"]["error"]["message"] == _UPDATING


async def test_an_operator_reads_that_the_credential_was_refused(old_host: str) -> None:
    error = await sandbox_manager_routing.probe_sandbox_manager(_HOST, old_host, force=True)

    assert error == f"{sandbox_manager_routing.PROBE_CREDENTIAL_REFUSED} ({old_host})"


async def test_the_replay_keeps_a_turns_terminals_until_the_host_takes_the_credential(
    client: AsyncClient,  # noqa: F811
    store: FakeStorage,  # noqa: F811
    running: tuple[str, dict[str, str]],
    old_host: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job_id, auth = running
    await client.post(
        f"/v1/agent/worker/jobs/{job_id}/finish", json={"state": "succeeded"}, headers=auth
    )
    job = store.jobs[job_id]
    row = {**job, "id": job_id, "updated_at": 1, "host": _HOST, "sandbox_manager_url": old_host}
    monkeypatch.setattr(store, "terminal_resume_page", AsyncMock(return_value=[row]), raising=False)

    await _reconcile_settled_terminals(store, cursor=ReplayCursor())
    assert job["terminal_resume_pending"] is True

    monkeypatch.setattr(sandbox_manager_routing, "sandbox_manager_token", lambda *, host: _BEFORE)
    await _reconcile_settled_terminals(store, cursor=ReplayCursor())
    assert job["terminal_resume_pending"] is False


async def test_a_sign_in_goes_on_to_a_host_that_can_serve_it(
    old_host: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    updated = SimpleNamespace(create_ephemeral_sign_in=AsyncMock(return_value={"session_id": "s"}))
    route = sandbox_manager_routing.sandbox_manager_for_host
    monkeypatch.setattr(
        kept_logins,
        "sandbox_manager_for_host",
        lambda host: updated if host["host"] == "updated" else route(host),
    )
    hosts = [
        {
            "host": name,
            "status": "online",
            "sandbox_manager_url": old_host,
            "runtime_versions_available": {"claude": ["1"]},
        }
        for name in ("not-updated", "updated")
    ]
    held: list[str] = []
    logins = SimpleNamespace(
        hold_sign_in_slot=AsyncMock(side_effect=lambda **slot: held.append(slot["host"]) or True),
        release_sign_in_slot=AsyncMock(),
    )
    storage: Any = SimpleNamespace(
        host_pool=SimpleNamespace(runner_pool=AsyncMock(return_value=(hosts, None, {}, None))),
        subscription_logins=logins,
    )

    manager, session = await kept_logins._start_on_a_host(
        storage, runtime="claude", slot_id="slot", rows=24, cols=80
    )

    assert (manager, session) == (updated, {"session_id": "s"})
    assert held == ["not-updated", "updated"]
    logins.release_sign_in_slot.assert_awaited_once_with(slot_id="slot")


async def test_a_refusal_is_asked_for_again_and_any_other_answer_is_kept(
    old_host: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = {"host": _HOST, "sandbox_manager_url": old_host}
    assert await sandbox_manager_routing.refuses_our_credential(host)

    monkeypatch.setattr(sandbox_manager_routing, "sandbox_manager_token", lambda *, host: _BEFORE)
    assert not await sandbox_manager_routing.refuses_our_credential(host)

    monkeypatch.setattr(
        sandbox_manager_routing, "_client_for", lambda host: pytest.fail("asked again")
    )
    assert not await sandbox_manager_routing.refuses_our_credential(host)


@pytest.mark.parametrize("url", [None, "", "http://127.0.0.1:9"])
async def test_a_host_without_a_reachable_manager_is_not_one_that_refuses(url: str | None) -> None:
    host = {"host": _HOST, "sandbox_manager_url": url}

    assert not await sandbox_manager_routing.refuses_our_credential(host)
