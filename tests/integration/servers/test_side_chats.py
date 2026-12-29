"""A conversation's side chats: the one list that names them, and the places they take."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from tests.integration.servers.test_fork_own_sandbox import _chat, _forked, host as host
from tests.integration.servers.test_pending_message_queue import api as api

from cloud_agent.api._owner_auth import authenticate_agent_owner

if TYPE_CHECKING:
    from tests.integration.servers.test_fork_host_answers import _Host
    from tests.integration.servers.test_pending_message_queue import Api

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _side_chat(api: Api, job: dict[str, Any], key: str) -> dict[str, Any]:
    return await _forked(api, job, key, workspace="shared", side_chat=True)


async def _listed(api: Api, thread_id: str) -> list[dict[str, Any]]:
    response = await api.client.get(f"/v1/agent/threads/{thread_id}/side-chats")
    assert response.status_code == 200, response.text
    return response.json()["side_chats"]


async def test_the_list_names_each_side_chat_with_its_own_first_message(
    api: Api, host: _Host
) -> None:
    job = await _chat(api)
    assert await _listed(api, job["thread_id"]) == []
    quiet = await _side_chat(api, job, "quiet")
    asked = await _side_chat(api, job, "asked")
    # A chat that shares the workspace is in the task lists, and not here.
    await _forked(api, job, "beside", workspace="shared")
    sent = await api.send(asked["thread_id"], "Why is it slow? " * 20)
    assert sent.status_code == 201, sent.text

    listed = await _listed(api, job["thread_id"])

    assert [chat["thread_id"] for chat in listed] == [asked["thread_id"], quiet["thread_id"]]
    first, second = listed
    assert first["job_id"] == sent.json()["job"]["id"]
    assert first["state"] == "queued"
    assert first["first_message"] == ("Why is it slow? " * 20)[:200]
    assert (second["job_id"], second["state"]) == (quiet["id"], "succeeded")
    assert second["first_message"] is None, "the copied messages are the conversation's"
    for chat, made in ((first, asked), (second, quiet)):
        assert chat["sandbox_id"] == made["sandbox_id"]
        assert chat["fork_anchor_job_id"] == made["fork_anchor_job_id"] == job["id"]


async def test_a_listed_side_chat_can_be_stopped_and_deleted(api: Api, host: _Host) -> None:
    job = await _chat(api)
    kept, gone = await _side_chat(api, job, "kept"), await _side_chat(api, job, "gone")
    assert (await api.send(gone["thread_id"], "Look at it")).status_code == 201

    [listed] = [c for c in await _listed(api, job["thread_id"]) if c["state"] == "queued"]
    stopped = await api.client.post(f"/v1/agent/jobs/{listed['job_id']}/cancel")
    assert stopped.status_code == 200, stopped.text
    states = {c["thread_id"]: c["state"] for c in await _listed(api, job["thread_id"])}
    assert states == {gone["thread_id"]: "cancelled", kept["thread_id"]: "succeeded"}

    deleted = await api.client.post(
        "/v1/agent/sessions/delete", json={"thread_ids": [gone["thread_id"]]}
    )
    assert deleted.status_code == 200, deleted.text
    assert [c["thread_id"] for c in await _listed(api, job["thread_id"])] == [kept["thread_id"]]


async def test_the_list_is_only_the_owners(api: Api, host: _Host) -> None:
    job = await _chat(api)
    await _side_chat(api, job, "side")
    url = f"/v1/agent/threads/{job['thread_id']}/side-chats"
    owner = api.app.dependency_overrides[authenticate_agent_owner]()

    api.app.dependency_overrides[authenticate_agent_owner] = lambda: {**owner, "user_id": "other"}
    assert (await api.client.get(url)).status_code == 404

    api.app.dependency_overrides[authenticate_agent_owner] = lambda: owner
    await api.client.post("/v1/agent/sessions/delete", json={"thread_ids": [job["thread_id"]]})
    assert (await api.client.get(url)).status_code == 404
