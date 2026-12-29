"""A chat that never started a workspace says so in its Terminal and Files tabs."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

# Imported pytest fixtures are intentionally named by test parameters.
# ruff: noqa: F811
import pytest
from httpx import (
    ASGITransport,
    AsyncClient,
)
from tests.support.jobs import (  # noqa: F401 - shared pytest fixtures
    _api_key_secret,
    _attach_shared_workspace,
    _build_app,
    _create_job,
    _send,
    store,
)

from cloud_agent.application import chat_workspace

if TYPE_CHECKING:
    from tests.support.fake_storage import (
        FakeStorage,
    )

pytestmark = pytest.mark.asyncio

NEVER_STARTED = {
    "type": "workspace_not_started",
    "message": "This chat never started a workspace: none of its turns ran. "
    "Send a message to start one.",
}


def _no_host_took_it(store: FakeStorage, monkeypatch) -> None:
    """No host ever took a turn of the chat, so none is found for it, as in a real store."""

    async def no_host(*, job_id: str) -> None:
        return None

    monkeypatch.setattr(store, "host_for_job", no_host)


async def _workspace_answers(client: AsyncClient, job_id: str) -> dict[str, object]:
    """What each workspace request of the Terminal and Files tabs is answered."""
    base = f"/v1/agent/jobs/{job_id}"
    answers = {
        "list terminals": await client.get(f"{base}/terminals"),
        "open a terminal": await client.post(f"{base}/terminals", json={"rows": 24, "cols": 80}),
        "open a terminal with its stream": await client.post(
            f"{base}/terminals/open", json={"rows": 24, "cols": 80}
        ),
        "list files": await client.get(f"{base}/files"),
        "read a file": await client.get(f"{base}/files", params={"path": "README.md"}),
        "save a file": await client.put(
            f"{base}/files", params={"path": "README.md"}, json={"content": "x"}
        ),
        "show an image": await client.get(f"{base}/files/image", params={"path": "shot.png"}),
        "download a file": await client.get(
            f"{base}/files/download", params={"path": "report.pdf"}
        ),
        "download a file as it was": await client.get(
            f"{base}/git/file", params={"path": "plot.png"}
        ),
        "list screenshots": await client.get(f"{base}/artifacts/images"),
        "download": await client.get(f"{base}/workspace/archive"),
    }
    return {
        name: (response.status_code, response.json()["detail"]["error"])
        for name, response in answers.items()
    }


async def test_a_chat_stopped_while_queued_never_started_a_workspace(
    store: FakeStorage, monkeypatch
):
    _no_host_took_it(store, monkeypatch)
    async with AsyncClient(
        transport=ASGITransport(app=_build_app(store)), base_url="http://test"
    ) as client:
        job_id = await _create_job(client)
        stopped = await client.post(f"/v1/agent/jobs/{job_id}/cancel")
        assert stopped.json()["state"] == "cancelled"
        answers = await _workspace_answers(client, job_id)

    assert answers == dict.fromkeys(answers, (409, NEVER_STARTED))


async def test_an_earlier_turn_waits_with_the_chat_whose_next_turn_is_queued(
    store: FakeStorage, monkeypatch
):
    """A turn stopped before it ran belongs to a chat whose next message is on its way."""
    _no_host_took_it(store, monkeypatch)
    async with AsyncClient(
        transport=ASGITransport(app=_build_app(store)), base_url="http://test"
    ) as client:
        first = await _create_job(client)
        stopped = await client.post(f"/v1/agent/jobs/{first}/cancel")
        assert stopped.json()["state"] == "cancelled"
        sent = await _send(client, store, first, {"prompt": "try again"})
        assert sent.status_code == 201
        queued = sent.json()["job"]
        assert queued["state"] == "queued"
        answers = await _workspace_answers(client, first)
        assert answers == await _workspace_answers(client, queued["id"])

    assert (409, NEVER_STARTED) not in answers.values()


async def test_a_queued_chat_files_tab_waits_as_its_terminal_does(store: FakeStorage, monkeypatch):
    """Its Files tab is not told the chat has no sandbox manager: it is not ready yet."""
    _no_host_took_it(store, monkeypatch)
    async with AsyncClient(
        transport=ASGITransport(app=_build_app(store)), base_url="http://test"
    ) as client:
        job_id = await _create_job(client)
        answers = await _workspace_answers(client, job_id)

    terminal = answers.pop("list terminals")
    assert terminal == (
        409,
        {
            "type": "workspace_not_ready",
            "message": "The workspace is temporarily locked while the agent prepares or saves it.",
        },
    )
    # The download answers that the chat has no retained workspace yet, as before.
    assert answers.pop("download")[1]["type"] == "workspace_unavailable"
    assert answers == dict.fromkeys(answers, terminal)


@pytest.mark.parametrize("state", ["provisioning", "starting"])
@pytest.mark.parametrize("stopped", [True, False])
async def test_looking_at_the_files_makes_no_sandbox(
    store: FakeStorage, monkeypatch, state: str, stopped: bool
):
    """A server has the chat but has not made its container, which only a turn may ask for."""
    manager = AsyncMock()

    async def host(*, job_id: str) -> dict[str, str]:
        return {"host": "runner-test", "sandbox_manager_url": "http://sandbox-manager"}

    monkeypatch.setattr(store, "host_for_job", host)
    monkeypatch.setattr(chat_workspace, "sandbox_manager_for_host", lambda _host: manager)
    async with AsyncClient(
        transport=ASGITransport(app=_build_app(store)), base_url="http://test"
    ) as client:
        job_id = await _create_job(client)
        if stopped:
            assert (await client.post(f"/v1/agent/jobs/{job_id}/cancel")).status_code == 200
        _attach_shared_workspace(store, job_id)
        store.jobs[job_id]["thread_sandbox"].update(state=state, container_id=None)
        answers = await _workspace_answers(client, job_id)

    manager.register_shared_sandbox.assert_not_called()
    expected = "workspace_not_started" if stopped else "workspace_not_ready"
    assert {name: error["type"] for name, (_, error) in answers.items()} == dict.fromkeys(
        answers, expected
    )
