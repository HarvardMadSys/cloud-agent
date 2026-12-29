"""A chat that is deleted gives its place in the sandbox to the next one."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from tests.integration.servers.test_fork_own_sandbox import _chat, _forked, _post, host as host
from tests.integration.servers.test_pending_message_queue import api as api

if TYPE_CHECKING:
    from tests.integration.servers.test_fork_host_answers import _Host
    from tests.integration.servers.test_pending_message_queue import Api

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_SIDE = {"workspace": "shared", "side_chat": True}


async def _full(api: Api) -> tuple[dict[str, Any], list[str]]:
    """A chat whose sandbox has no place left, and the side chats in it."""
    job = await _chat(api)
    places = await api.pool.fetchval("SELECT resident_slot_capacity FROM agent_sandboxes")
    sides = [
        (await _forked(api, job, f"side-{number}", **_SIDE))["thread_id"]
        for number in range(places - 1)
    ]
    refused = await _post(api, job, "too many", **_SIDE)
    assert refused.json()["detail"]["error"]["type"] == "resident_capacity_exhausted"
    return job, sides


async def _delete(api: Api, thread_id: str) -> None:
    response = await api.client.post("/v1/agent/sessions/delete", json={"thread_ids": [thread_id]})
    assert response.status_code == 200, response.text


async def _slot(api: Api, thread_id: str) -> int | None:
    return await api.pool.fetchval(
        "SELECT resident_slot_id FROM agent_thread_sandbox_memberships WHERE thread_id = $1",
        thread_id,
    )


@pytest.mark.parametrize("residency", ["held", "ended before", "unknown to its manager"])
async def test_the_place_of_a_deleted_chat_is_free_at_once(
    api: Api, host: _Host, residency: str
) -> None:
    job, sides = await _full(api)
    place = await _slot(api, sides[0])
    if residency == "ended before":
        await api.pool.execute(
            "UPDATE agent_thread_sandbox_memberships SET residency_status = 'none' "
            "WHERE thread_id = $1",
            sides[0],
        )
    if residency == "unknown to its manager":
        # As after its restart: it is told of a chat again by that chat's next turn.
        with host.supervisor._state.lock:
            group = host.supervisor._state.members.pop(sides[0])
            del group.members[sides[0]]
    await _delete(api, sides[0])

    child = await _forked(api, job, "next", **_SIDE)

    assert await _slot(api, child["thread_id"]) == place
    assert await _slot(api, sides[0]) is None
    # Only that one was free.
    refused = await _post(api, job, "too many again", **_SIDE)
    assert refused.json()["detail"]["error"]["type"] == "resident_capacity_exhausted"


async def test_the_place_stays_taken_while_the_host_does_not_confirm(
    api: Api, host: _Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    job, sides = await _full(api)

    def lost(*_args: object, **_kwargs: object) -> None:
        raise OSError("no answer")

    with monkeypatch.context() as unanswered:
        unanswered.setattr(host.supervisor, "residency_lost", lost)
        await _delete(api, sides[0])
        refused = await _post(api, job, "next", **_SIDE)
    assert refused.json()["detail"]["error"]["type"] == "resident_capacity_exhausted"
    assert await _slot(api, sides[0]) is not None

    await _forked(api, job, "later", **_SIDE)
