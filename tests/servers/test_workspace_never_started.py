"""A chat that never started a workspace says so in its Terminal and Files tabs.

A chat's sandbox is made when a host first takes one of its turns. Stopped
while still queued, or refused before any host took it, a chat has none, and
nothing will make one until a new message is sent. Every workspace request
then answers that, not that the workspace is locked while the agent prepares
it or that the chat has no sandbox manager. A chat whose turn is still queued
is waiting for its sandbox: its Terminal and Files tabs are both answered that
the workspace is not ready yet, whichever of the chat's turns a request names.
"""

from __future__ import annotations

# Imported pytest fixtures are intentionally named by test parameters.
# ruff: noqa: F811
from tests.servers.test_agent_jobs_api import (  # noqa: F401 - shared pytest fixtures
    ASGITransport,
    AsyncClient,
    FakeStorage,
    _api_key_secret,
    _build_app,
    _create_job,
    _send,
    pytest,
    store,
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
        "list files": await client.get(f"{base}/files"),
        "read a file": await client.get(f"{base}/files", params={"path": "README.md"}),
        "save a file": await client.put(
            f"{base}/files", params={"path": "README.md"}, json={"content": "x"}
        ),
        "show an image": await client.get(f"{base}/files/image", params={"path": "shot.png"}),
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


async def test_a_chat_refused_before_a_host_took_it_never_started_one_either(
    store: FakeStorage, monkeypatch
):
    _no_host_took_it(store, monkeypatch)
    async with AsyncClient(
        transport=ASGITransport(app=_build_app(store)), base_url="http://test"
    ) as client:
        job_id = await _create_job(client)
        store.jobs[job_id]["state"] = "failed"
        answers = await _workspace_answers(client, job_id)

    assert answers == dict.fromkeys(answers, (409, NEVER_STARTED))


async def test_an_earlier_turn_waits_with_the_chat_whose_next_turn_is_queued(
    store: FakeStorage, monkeypatch
):
    """A turn stopped before it ran belongs to a chat whose next message is on its way.

    The chat is waiting for its sandbox, so a request that names the stopped
    turn is answered as one naming the queued turn is, not told to send a
    message that was already sent.
    """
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


async def test_a_queued_chat_is_still_waiting_for_its_workspace(store: FakeStorage, monkeypatch):
    _no_host_took_it(store, monkeypatch)
    async with AsyncClient(
        transport=ASGITransport(app=_build_app(store)), base_url="http://test"
    ) as client:
        job_id = await _create_job(client)
        base = f"/v1/agent/jobs/{job_id}"
        waiting = [
            await client.get(f"{base}/terminals"),
            await client.post(f"{base}/terminals", json={"rows": 24, "cols": 80}),
            await client.put(f"{base}/files", params={"path": "README.md"}, json={"content": "x"}),
        ]

    for response in waiting:
        assert response.status_code == 409
        assert response.json()["detail"]["error"]["type"] == "workspace_not_ready"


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
