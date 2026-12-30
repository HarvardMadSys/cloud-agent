"""Terminal controls for the job router: keystrokes, resizes and kills."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient

# Imported pytest fixtures are intentionally named by test parameters.
# ruff: noqa: F811
from tests.support.host_calls import HostOf
from tests.support.jobs import (  # noqa: F401 - shared pytest fixtures
    _api_key_secret,
    _attach_shared_workspace,
    _build_app,
    _claim_body,
    _create_job,
    _TerminalSessionSandboxManager,
    client,
    store,
)

from cloud_agent.api import jobs as jobs_api, worker
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent_shared.contract.manager_terminals import RESUME_TERMINALS, SUSPEND_TERMINALS

if TYPE_CHECKING:
    from tests.support.fake_storage import (
        FakeStorage,
    )
    from tests.support.host_calls import Asked

pytestmark = pytest.mark.asyncio


def _registering(sandbox_manager: _TerminalSessionSandboxManager) -> list[str]:
    """Record each manifest registration among the manager's calls."""
    registered: list[str] = []

    known = sandbox_manager.register

    async def register(asked: Asked) -> dict[str, Any]:
        registered.append(asked.path["thread_id"])
        sandbox_manager.calls.append(("register", asked.path["thread_id"]))
        return await known(asked)

    sandbox_manager.register = register  # type: ignore[method-assign]
    return registered


async def test_only_opening_a_terminal_counts_a_start(store: FakeStorage, monkeypatch):
    """Nothing else can start the container, and the manager labels no run with its fence.

    Counted anyway, it would leave the run's checkpoint one behind the group, which then could not
    leave its host. Input, a resize and a kill do not register the group either.
    """
    sandbox_manager = _TerminalSessionSandboxManager()
    registered = _registering(sandbox_manager)
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    app = _build_app(store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        job_id = await _create_job(client)
        workspace_id = _attach_shared_workspace(store, job_id)
        store.jobs[job_id]["thread_sandbox"]["state"] = "stopped"
        store.jobs[job_id]["state"] = "succeeded"
        terminal = f"/v1/agent/jobs/{job_id}/terminals/term_1"
        controls = [
            await client.post(f"{terminal}/input", json={"data": "bHMK"}),
            await client.post(f"{terminal}/resize", json={"rows": 30, "cols": 100}),
            await client.delete(terminal),
        ]
        fenced_by_controls = list(store.workspace_start_fences)
        registered_by_controls = list(registered)
        reads = [
            await client.get(f"/v1/agent/jobs/{job_id}/terminals"),
            await client.get(f"{terminal}/stream"),
        ]
        fenced_by_reads = list(store.workspace_start_fences)
        opened = await client.post(
            f"/v1/agent/jobs/{job_id}/terminals", json={"rows": 24, "cols": 80}
        )

    assert [response.status_code for response in [*controls, *reads, opened]] == [200] * 6
    assert fenced_by_controls == []
    assert registered_by_controls == []
    assert fenced_by_reads == []
    assert store.workspace_start_fences == [workspace_id]
    assert sandbox_manager.calls == [
        ("input", workspace_id, "term_1", "bHMK"),
        ("resize", workspace_id, "term_1", 30, 100),
        ("delete", workspace_id, "term_1"),
        ("register", workspace_id),
        ("list", workspace_id),
        ("register", workspace_id),
        ("stream", workspace_id, "term_1", 0),
        ("register", workspace_id),
        ("create", workspace_id, 24, 80),
    ]


async def test_a_cancel_resumes_paused_terminals_without_counting_a_start(
    store: FakeStorage, monkeypatch
):
    """Counted, it would leave the cancelled turn's run and its checkpoint one start behind."""
    sandbox_manager = _TerminalSessionSandboxManager()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    app = _build_app(store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        job_id = await _create_job(client)
        workspace_id = _attach_shared_workspace(store, job_id)
        store.jobs[job_id]["current_attempt_id"] = 100
        response = await client.post(f"/v1/agent/jobs/{job_id}/cancel")

    assert response.status_code == 200, response.text
    assert sandbox_manager.calls == [("resume_all", workspace_id, job_id)]
    assert store.workspace_start_fences == []


async def test_a_cancel_is_answered_while_the_host_does_not_answer(store: FakeStorage, monkeypatch):
    """The turn has ended. Its terminals stay marked, and the replay resumes them."""
    sandbox_manager = _TerminalSessionSandboxManager()

    async def silent(_asked: Asked):
        await asyncio.Event().wait()

    monkeypatch.setattr(sandbox_manager, "resume_terminals", silent)
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    monkeypatch.setattr(jobs_api, "CANCEL_RESUME_TIMEOUT_S", 0.05)
    app = _build_app(store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        job_id = await _create_job(client)
        _attach_shared_workspace(store, job_id)
        async with asyncio.timeout(10):
            response = await client.post(f"/v1/agent/jobs/{job_id}/cancel")

    assert (response.status_code, response.json()["state"]) == (200, "cancelled")
    assert store.jobs[job_id]["terminal_resume_pending"] is True


async def test_a_terminal_that_cannot_be_opened_counts_no_start(store: FakeStorage, monkeypatch):
    """Refused, or with a settled turn's terminals still paused, nothing was started."""
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError

    sandbox_manager = _TerminalSessionSandboxManager()

    async def unreachable(_asked: Asked):
        raise SandboxManagerError(503, "The live workspace is temporarily unavailable.")

    monkeypatch.setattr(sandbox_manager, "resume_terminals", unreachable)
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    app = _build_app(store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        job_id = await _create_job(client)
        _attach_shared_workspace(store, job_id)
        store.jobs[job_id]["state"] = "succeeded"
        terminals = f"/v1/agent/jobs/{job_id}/terminals"
        size = {"rows": 24, "cols": 80}
        no_subscription = await client.post(terminals, json={**size, "sign_in": True})
        store.jobs[job_id]["terminal_resume_pending"] = True
        still_paused = await client.post(terminals, json=size)

    assert (no_subscription.status_code, still_paused.status_code) == (409, 503)
    assert store.workspace_start_fences == []
    assert sandbox_manager.calls == []


@pytest.mark.parametrize("state", ["cold", "restoring", "host_revoked"])
async def test_terminal_calls_to_a_moved_or_stranded_group_keep_their_conflicts(
    store: FakeStorage, monkeypatch, state: str
):
    """A group a checkpoint holds, or one on a removed host, answers as it always has."""
    from cloud_agent.application.workspace.chat_workspace import (
        workspace_host_removed,
        workspace_restoring,
    )

    sandbox_manager = _TerminalSessionSandboxManager()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    app = _build_app(store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        job_id = await _create_job(client)
        _attach_shared_workspace(store, job_id)
        store.jobs[job_id]["thread_sandbox"]["state"] = state
        store.jobs[job_id]["state"] = "succeeded"
        terminal = f"/v1/agent/jobs/{job_id}/terminals/term_1"
        responses = [
            await client.post(f"{terminal}/input", json={"data": "bHMK"}),
            await client.post(f"{terminal}/resize", json={"rows": 30, "cols": 100}),
            await client.delete(terminal),
            await client.get(f"/v1/agent/jobs/{job_id}/terminals"),
            await client.get(f"{terminal}/stream"),
        ]

    expected = workspace_host_removed() if state == "host_revoked" else workspace_restoring()
    for response in responses:
        assert response.status_code == 409
        assert response.json()["detail"] == {
            "error": {"type": expected.type, "message": expected.message}
        }
    assert sandbox_manager.calls == []


async def test_a_keystroke_registers_a_chat_its_restarted_manager_forgot_and_is_sent_again(
    store: FakeStorage, monkeypatch
):
    """A restarted manager has lost the forked chats' aliases with its terminals."""
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError

    sandbox_manager = _TerminalSessionSandboxManager()
    registered = _registering(sandbox_manager)
    write = sandbox_manager.terminal_input

    async def terminal_input(asked: Asked):
        if not registered:
            sandbox_manager.calls.append(("refused", asked.workspace_id))
            raise SandboxManagerError(404, "shared chat workspace is not materialized")
        return await write(asked)

    monkeypatch.setattr(sandbox_manager, "terminal_input", terminal_input)
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    app = _build_app(store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        job_id = await _create_job(client)
        workspace_id = _attach_shared_workspace(store, job_id)
        store.jobs[job_id]["state"] = "succeeded"
        terminal = f"/v1/agent/jobs/{job_id}/terminals/term_1"
        first = await client.post(f"{terminal}/input", json={"data": "bHMK"})
        second = await client.post(f"{terminal}/input", json={"data": "cHdkCg=="})

    assert (first.status_code, second.status_code) == (200, 200)
    assert sandbox_manager.calls == [
        ("refused", workspace_id),
        ("register", workspace_id),
        ("input", workspace_id, "term_1", "bHMK"),
        ("input", workspace_id, "term_1", "cHdkCg=="),
    ]
    assert store.workspace_start_fences == []


async def test_a_keystroke_to_a_workspace_its_manager_still_lacks_is_a_conflict(
    store: FakeStorage, monkeypatch
):
    """Registered again and still unknown there, the chat has no live terminal workspace."""
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError

    sandbox_manager = _TerminalSessionSandboxManager()
    _registering(sandbox_manager)

    async def terminal_input(asked: Asked):
        sandbox_manager.calls.append(("refused", asked.workspace_id))
        raise SandboxManagerError(404, "shared chat workspace is not materialized")

    monkeypatch.setattr(sandbox_manager, "terminal_input", terminal_input)
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    app = _build_app(store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        job_id = await _create_job(client)
        workspace_id = _attach_shared_workspace(store, job_id)
        response = await client.post(
            f"/v1/agent/jobs/{job_id}/terminals/term_1/input", json={"data": "bHMK"}
        )

    assert response.status_code == 409
    assert response.json()["detail"] == {
        "error": {
            "type": "workspace_unavailable",
            "message": "This chat has no live terminal workspace.",
        }
    }
    assert sandbox_manager.calls == [
        ("refused", workspace_id),
        ("register", workspace_id),
        ("refused", workspace_id),
    ]


async def test_a_keystroke_first_resumes_a_settled_turns_terminals(store: FakeStorage, monkeypatch):
    """A resume the settling turn could not confirm is repaired by the next keystroke too."""
    sandbox_manager = _TerminalSessionSandboxManager()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    app = _build_app(store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        job_id = await _create_job(client)
        workspace_id = _attach_shared_workspace(store, job_id)
        store.jobs[job_id]["state"] = "cancelled"
        store.jobs[job_id]["terminal_resume_pending"] = True
        first = await client.post(
            f"/v1/agent/jobs/{job_id}/terminals/term_1/input", json={"data": "bHMK"}
        )
        second = await client.post(
            f"/v1/agent/jobs/{job_id}/terminals/term_1/input", json={"data": "bHMK"}
        )

    assert (first.status_code, second.status_code) == (200, 200)
    assert sandbox_manager.calls == [
        ("resume_all", workspace_id, job_id),
        ("input", workspace_id, "term_1", "bHMK"),
        ("input", workspace_id, "term_1", "bHMK"),
    ]
    assert store.jobs[job_id]["terminal_resume_pending"] is False
    assert store.workspace_start_fences == []


async def test_a_member_who_left_the_team_keeps_no_terminal_but_may_close_it(
    store: FakeStorage, monkeypatch
):
    """A terminal of a chat on a team's environment runs a shell holding the team's values."""
    sandbox_manager = _TerminalSessionSandboxManager()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    app = _build_app(store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        job_id = await _create_job(client)
        workspace_id = _attach_shared_workspace(store, job_id)
        claimed = await store.attempt_commands.claim_job(
            worker_id="worker-1",
            lease_ttl_seconds=60,
            host="runner-test",
            host_credential_hash="test-credential-hash",
        )
        assert claimed is not None
        await store.attempt_commands.append_event(
            attempt_id=claimed["attempt_id"],
            lease_generation=claimed["lease_generation"],
            event_type="lifecycle",
            payload={"phase": "workspace_ready"},
        )
        store.jobs[job_id]["environment_binding_id"] = "aenvb_team"
        assert (await client.get(f"/v1/agent/jobs/{job_id}/terminals")).status_code == 200
        store.revoked_team_bindings = {"aenvb_team"}
        sandbox_manager.calls.clear()

        refused = [
            await client.post(
                f"/v1/agent/jobs/{job_id}/terminals/term_1/input", json={"data": "eA=="}
            ),
            await client.post(
                f"/v1/agent/jobs/{job_id}/terminals/term_1/resize", json={"rows": 30, "cols": 100}
            ),
            await client.get(f"/v1/agent/jobs/{job_id}/terminals"),
            await client.get(f"/v1/agent/jobs/{job_id}/terminals/term_1/stream"),
        ]
        killed = await client.delete(f"/v1/agent/jobs/{job_id}/terminals/term_1")

    assert [response.status_code for response in refused] == [409] * 4
    assert all("no longer a member" in response.json()["detail"] for response in refused)
    assert killed.status_code == 200
    assert sandbox_manager.calls == [("delete", workspace_id, "term_1")]


async def test_finish_restores_terminal_suspension_when_repository_bases_lose_the_lease(
    client: AsyncClient, store: FakeStorage, monkeypatch: pytest.MonkeyPatch
):
    job_id = await _create_job(client)
    claim = await client.post("/v1/agent/worker/claim", json=_claim_body())
    auth = {"Authorization": f"Bearer {claim.json()['worker_token']}"}
    resume = AsyncMock(return_value={"ok": True, "resumed": 0})
    suspend = AsyncMock(return_value={"ok": True, "suspended": 0})
    manager = HostOf({RESUME_TERMINALS: resume, SUSPEND_TERMINALS: suspend})
    monkeypatch.setattr(worker, "_worker_sandbox_manager", AsyncMock(return_value=manager))
    record = AsyncMock(return_value=False)
    monkeypatch.setattr(store.projects, "record_thread_repository_bases", record)

    response = await client.post(
        f"/v1/agent/worker/jobs/{job_id}/finish",
        json={"state": "succeeded", "repository_bases": {"owner/name": "a" * 40}},
        headers=auth,
    )

    assert response.status_code == 409
    record.assert_awaited_once()
    assert record.await_args.kwargs["repository_bases"] == [("owner/name", "a" * 40)]
    resume.assert_awaited_once()
    (resumed,) = resume.await_args.args
    assert resumed.request.job_id == job_id
    # The same turn's, in the same workspace.
    suspend.assert_awaited_once_with(resumed)
    assert store.jobs[job_id]["state"] == "running"
