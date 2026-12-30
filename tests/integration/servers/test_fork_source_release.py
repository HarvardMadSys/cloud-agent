"""A Fork that ends before its host could fork gives its source chat back at once.

While a Fork is in progress no host is given the source chat's next turn, and the chat cannot be
deleted. The routes and the store are the real ones; the sandbox manager is a transport behind the
real client.

The database is required (``-m dbtest``); a missing one fails, never skips.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from tests.integration.servers.test_pending_message_queue import (
    _OWNER,
    _REPO,
    Api,
    _claim_body,
    api as api,
)
from tests.support.model_connections import verified_connection
from tests.support.session_requests import REGISTERED

from cloud_agent.application.turns import session_fork
from cloud_agent.domain.model_connections import ModelConnectionUnusable
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient
from cloud_agent_shared.sandbox_restore import START_FENCE_HEADER

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BUSY = "Environment preparation waits for active workspace operations"
_EXPIRE_COORDINATOR_SQL = (
    "UPDATE agent_session_forks SET coordinator_lease_expires_at = NOW() - INTERVAL '1 second'"
)


class _Host:
    """The sandbox manager of the chat's host: reachable, and busy when asked to prepare."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str | None]] = []
        self.answers: dict[str, httpx.Response | Exception] = {
            "register": httpx.Response(200, json=REGISTERED),
            "prepare": httpx.Response(409, json={"detail": _BUSY}),
            "fork": httpx.Response(502, json={"detail": "the CLI could not fork this session"}),
            "end": httpx.Response(200, json={"ended": False}),
        }
        self.http = httpx.AsyncClient(transport=httpx.MockTransport(self._answer))
        self.known = True

    def client(self) -> SandboxManagerClient | None:
        if not self.known:
            return None
        return SandboxManagerClient("http://sandbox-manager", "secret", client=self.http)

    def _answer(self, request: httpx.Request) -> httpx.Response:
        action = request.url.path.rpartition("/")[2]
        if action == "health":
            return httpx.Response(200, json={"ok": True})
        if action not in {"register", "end"}:
            # A preparation names its start fence in a header, a Fork in its body.
            fence = request.headers.get(START_FENCE_HEADER)
            if action == "fork":
                fence = str(json.loads(request.content)["start_seq"])
            self.requests.append((action, fence))
        answer = self.answers[action]
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest_asyncio.fixture
async def host(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[_Host]:
    host = _Host()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _row: host.client())
    yield host
    await host.http.aclose()


async def _settled_chat(api: Api, *, environment: bool = False) -> dict[str, Any]:
    """A chat whose one turn has run and settled, ready to fork."""
    chosen: dict[str, Any] = {}
    if environment:
        saved = await api.store.environments.save_environment(
            _OWNER,
            repo=_REPO,
            name="Development",
            environment_id=None,
            revision=0,
            document={"setup_script": "npm ci"},
            edits=[],
        )
        chosen = {"environment_id": saved["id"], "environment_revision": saved["revision"]}
    job = await api.create(**chosen)
    await api.run(job)
    return job


async def _fork(api: Api, job: dict[str, Any], key: str) -> dict[str, str]:
    """The error the owner is answered when forking ``job`` under ``key``."""
    response = await api.client.post(
        f"/v1/agent/jobs/{job['id']}/fork", headers={"Idempotency-Key": key}
    )
    assert response.status_code >= 400, response.text
    return response.json()["detail"]["error"]


async def _claimed_next(api: Api, thread_id: str, **fields: Any) -> bool:
    """Whether the host is given the chat's next message."""
    sent = await api.send(thread_id, "carry on", **fields)
    assert sent.status_code == 201, sent.text
    claim = await api.client.post("/v1/agent/worker/claim", json=_claim_body("w"))
    assert claim.status_code == 200, claim.text
    return claim.json() is not None and claim.json()["job_id"] == sent.json()["job"]["id"]


async def _group(api: Api, thread_id: str) -> dict[str, Any]:
    row = await api.pool.fetchrow(
        "SELECT g.start_seq, g.active_operation_count, g.idle_deadline, m.resident_state, "
        "       m.native_state, m.fork_operation_id "
        "FROM agent_thread_sandbox_memberships m JOIN agent_sandboxes g ON g.id = m.sandbox_id "
        "WHERE m.thread_id = $1",
        thread_id,
    )
    return dict(row)


async def _children(api: Api, thread_id: str) -> list[tuple[bool, Any]]:
    """Each Fork's child of the chat: whether it is deleted, and the slot it holds."""
    rows = await api.pool.fetch(
        "SELECT t.deleted_at IS NOT NULL AS deleted, m.resident_slot_id "
        "FROM agent_session_forks f JOIN agent_threads t ON t.id = f.target_thread_id "
        "JOIN agent_thread_sandbox_memberships m ON m.thread_id = t.id "
        "WHERE f.source_thread_id = $1",
        thread_id,
    )
    return [tuple(row.values()) for row in rows]


@pytest.mark.parametrize("why", ["connection_deleted", "host_unknown", "environment_refused"])
async def test_a_fork_refused_before_its_host_could_fork_ends_at_once(
    api: Api, host: _Host, why: str
) -> None:
    job = await _settled_chat(api, environment=why == "environment_refused")
    thread_id = job["thread_id"]
    before = await _group(api, thread_id)
    other = await verified_connection(api.store, _OWNER, name="other", models=("other-model",))
    if why == "connection_deleted":
        assert await api.store.model_connections.delete_model_connection(
            user_id=_OWNER, connection_id=api.connection["id"]
        )
    host.known = why != "host_unknown"

    refused = await _fork(api, job, "one")
    host.known = True

    assert refused["type"] == "native_fork_failed"
    assert await _fork(api, job, "one") == refused, "a replay reads the recorded failure"
    after = await _group(api, thread_id)
    assert after["idle_deadline"] is not None
    unchanged = ("active_operation_count", "resident_state", "native_state", "fork_operation_id")
    assert {key: after[key] for key in unchanged} == {key: before[key] for key in unchanged}
    assert await _children(api, thread_id) == [(True, None)]
    assert "fork" not in [action for action, _fence in host.requests]
    assert await _claimed_next(
        api, thread_id, model="other-model", model_connection_id=other["id"]
    ), "the chat's next turn waits for a Fork that has ended"


async def test_a_chat_can_be_deleted_after_its_fork_was_refused(api: Api, host: _Host) -> None:
    job = await _settled_chat(api, environment=True)
    await _fork(api, job, "one")

    deleted = await api.client.post(
        "/v1/agent/sessions/delete", json={"thread_ids": [job["thread_id"]]}
    )

    assert deleted.status_code == 200, deleted.text


async def test_a_fork_whose_preparation_lost_its_answer_ends_at_once(api: Api, host: _Host) -> None:
    """The host may have prepared the environment: the next Fork joins that run, under its own fence."""
    job = await _settled_chat(api, environment=True)
    host.answers["prepare"] = httpx.ReadTimeout("the answer was lost")

    refused = await _fork(api, job, "one")
    first = await _group(api, job["thread_id"])
    await _fork(api, job, "two")
    second = await _group(api, job["thread_id"])

    assert refused["type"] == "native_fork_failed"
    assert second["start_seq"] == first["start_seq"] + 1
    assert host.requests == [
        ("prepare", str(first["start_seq"])),
        ("prepare", str(second["start_seq"])),
    ]
    assert await _claimed_next(api, job["thread_id"])


async def test_a_repeated_request_does_not_end_a_fork_another_one_works_on(
    api: Api, host: _Host
) -> None:
    job = await _settled_chat(api)
    operation = await api.store.session_fork.prepare_session_fork(
        source_job_id=job["id"], user_id=_OWNER, idempotency_key="one"
    )
    assert operation is not None
    assert await api.store.session_fork.claim_session_fork_materialization(
        operation_id=operation["id"], coordinator_token="first request", lease_seconds=60
    )
    host.known = False

    assert (await _fork(api, job, "one"))["type"] == "sandbox_host_unavailable"
    assert await api.pool.fetchval("SELECT state FROM agent_session_forks") == "preparing"
    await api.pool.execute(_EXPIRE_COORDINATOR_SQL)
    assert (await _fork(api, job, "one"))["type"] == "native_fork_failed"


async def test_a_repeated_fork_names_a_start_of_its_own(api: Api, host: _Host) -> None:
    """Its run may start the container, and only a checkpoint naming the group's count covers it."""
    job = await _settled_chat(api, environment=True)
    prepared = {"binding_id": "binding", "container_id": "box", "boot_id": "boot", "steps": []}
    host.answers["prepare"] = httpx.Response(200, json=prepared)
    await _fork(api, job, "one")
    first = (await _group(api, job["thread_id"]))["start_seq"]
    assert host.requests == [("prepare", str(first)), ("fork", str(first))]

    # Counted now, the start would leave the first request's run one behind.
    assert (await _fork(api, job, "one"))["type"] == "fork_in_progress"
    assert (await _group(api, job["thread_id"]))["start_seq"] == first

    await api.pool.execute(_EXPIRE_COORDINATOR_SQL)
    await _fork(api, job, "one")

    repeated = (await _group(api, job["thread_id"]))["start_seq"]
    assert repeated == first + 1
    assert host.requests[2:] == [("prepare", str(repeated)), ("fork", str(repeated))]


@pytest.mark.parametrize(
    "end",
    [
        httpx.Response(200, json={"ended": False}),
        httpx.Response(404, json={"detail": "Not Found"}),
        httpx.ReadTimeout("the answer was lost"),
    ],
    ids=["still running", "refused", "lost"],
)
async def test_a_fork_its_host_failed_stays_for_a_retry_to_recover(
    api: Api, host: _Host, end: httpx.Response | Exception
) -> None:
    """The host has not ended it, so an earlier request may still make the child."""
    job = await _settled_chat(api)
    host.answers["end"] = end

    refused = await _fork(api, job, "one")

    assert refused["type"] == "workspace_unavailable"
    assert await api.pool.fetchval("SELECT state FROM agent_session_forks") == "preparing"
    # The retry finds the host gone: what the first request may have made is still there.
    await api.pool.execute(_EXPIRE_COORDINATOR_SQL)
    host.known = False
    assert (await _fork(api, job, "one"))["type"] == "sandbox_host_unavailable"
    assert await api.pool.fetchval("SELECT state FROM agent_session_forks") == "preparing"


async def test_a_refused_credential_gives_up_the_claim_of_a_fork_its_host_has_not_ended(
    api: Api, host: _Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    """This request asked the host for no Fork, so a repeated one need not wait for it."""
    job = await _settled_chat(api)
    refused = AsyncMock(side_effect=ModelConnectionUnusable("changed"))
    with monkeypatch.context() as changed:
        changed.setattr(session_fork, "connection_residency_credential", refused)
        first = await _fork(api, job, "one")

    assert first["type"] not in {"native_fork_failed", "fork_in_progress"}
    assert await api.pool.fetchval("SELECT state FROM agent_session_forks") == "preparing"
    assert not await api.pool.fetchval(
        "SELECT count(*) FROM agent_thread_sandbox_memberships WHERE residency_status <> 'none'"
    )
    await _fork(api, job, "one")
    assert [action for action, _fence in host.requests] == ["fork"]
