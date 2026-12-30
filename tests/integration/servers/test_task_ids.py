"""A task's path takes the task's own id or the id of any of its turns, of its owner alone."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

# ruff: noqa: F811
from tests.integration.servers.test_pending_message_queue import (
    api as base,  # noqa: F401 - a shared pytest fixture
)

from cloud_agent.api import mcp_thread_bindings, ssh_servers, trajectories
from cloud_agent.api._owner_auth import authenticate_agent_owner

if TYPE_CHECKING:
    from tests.integration.servers.test_pending_message_queue import Api

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

#: One route that works with a turn of the task, and one that works with its conversation.
_READS = ("", "/stats", "/trajectory", "/messages", "/goal", "/mcp-bindings", "/ssh-bindings")


@pytest.fixture
def api(base: Api) -> Api:
    """The API with every route these tests read."""
    for surface in (mcp_thread_bindings, ssh_servers, trajectories):
        base.app.include_router(surface.router)
    return base


async def _two_turns(api: Api) -> tuple[str, str, str]:
    """A task whose first turn has ended and whose second is its newest: its id and theirs."""
    first = await api.create()
    await api.finish(await api.start(first))
    sent = await api.send(first["thread_id"], "and then")
    assert sent.status_code == 201, sent.text
    return first["thread_id"], first["id"], sent.json()["job"]["id"]


@pytest.mark.parametrize("read", _READS)
async def test_every_id_of_a_task_reads_the_same_task(api: Api, read: str) -> None:
    answers = []
    for task_id in await _two_turns(api):
        answer = await api.client.get(f"/v1/tasks/{task_id}{read}")
        assert answer.status_code == 200, answer.text
        answers.append(answer.json())
    assert answers[0] == answers[1] == answers[2]


async def test_a_tasks_own_id_names_its_newest_turn(api: Api) -> None:
    thread_id, first, newest = await _two_turns(api)
    queries = api.store.conversation_queries
    owner = (await queries.get_job(first))["user_id"]

    assert await queries.newest_turn_id(thread_id=thread_id, user_id=owner) == newest
    assert await queries.newest_turn_id(thread_id=thread_id, user_id="another") is None
    assert await queries.owned_job_thread_id(job_id=first, user_id=owner) == thread_id
    assert await queries.owned_job_thread_id(job_id=first, user_id="another") is None


@pytest.mark.parametrize("read", _READS)
async def test_no_id_of_a_task_answers_another_owner_or_a_deleted_task(api: Api, read: str) -> None:
    ids = await _two_turns(api)

    async def refused() -> None:
        for task_id in (*ids, "athr_none", "ajob_none"):
            answer = await api.client.get(f"/v1/tasks/{task_id}{read}")
            assert answer.status_code == 404, (task_id, answer.text)
            # FastAPI's own answer, for a path with no route, has text here.
            assert answer.json()["detail"] != "Not Found", (task_id, read)

    signed_in: dict[str, Any] = {"user_id": "another", "role": "free", "authenticated": True}
    overrides = api.app.dependency_overrides
    owner = overrides[authenticate_agent_owner]
    overrides[authenticate_agent_owner] = lambda: signed_in
    await refused()
    overrides[authenticate_agent_owner] = owner
    gone = await api.client.post("/v1/tasks/delete", json={"thread_ids": [ids[0]]})
    assert gone.status_code == 200, gone.text
    await refused()


async def test_a_change_takes_any_id_and_answers_what_it_saved(api: Api) -> None:
    thread_id, first, _newest = await _two_turns(api)
    untouched = dict.fromkeys(["title", "archived", "archived_at", "pinned", "pinned_at"])

    async def change(task_id: str, **body: Any) -> dict[str, Any]:
        answer = await api.client.patch(f"/v1/tasks/{task_id}", json=body)
        assert answer.status_code == 200, answer.text
        return answer.json()

    named = await change(thread_id, title="  Named  ")
    assert named == untouched | {"thread_id": thread_id, "title": "Named"}
    pinned = await change(first, pinned=True)
    assert pinned["pinned"] is True and pinned["pinned_at"] is not None
    assert (await change(thread_id, pinned=False))["pinned_at"] is None
    archived = await change(thread_id, archived=True)
    assert archived["archived"] is True and archived["archived_at"] is not None
    assert (await change(first, archived=False))["archived_at"] is None


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"title": None},
        {"title": "A", "pinned": True},
        {"pinned": True, "archived": False},
        {"title": "A", "state": "done"},
    ],
)
async def test_a_request_makes_exactly_one_change(api: Api, body: dict[str, Any]) -> None:
    thread_id, *_turns = await _two_turns(api)
    answer = await api.client.patch(f"/v1/tasks/{thread_id}", json=body)
    assert answer.status_code == 422, answer.text
