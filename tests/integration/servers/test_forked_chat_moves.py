"""Whether the checkpoint of a forked chat's sandbox covers it, so that it can move to another host.

The routes, the store and the host's supervisor are the real ones, as in
``test_fork_host_answers``, and each receipt holds what that supervisor writes into it.

The database is required (``-m dbtest``); a missing one fails, never skips.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest
from tests.integration.servers.test_fork_host_answers import _forked, _Host, host as host
from tests.integration.servers.test_fork_source_release import _settled_chat
from tests.integration.servers.test_pending_message_queue import api as api

from cloud_agent.storage._sql.hosts import COVERED_GROUP_SQL
from cloud_agent.storage._sql.move_out import UNMOVABLE_GROUP_SQL
from cloud_agent_host.archive.sandbox_checkpoint_store import checkpoint_members
from cloud_agent_shared.sandbox_archive_keys import checkpoint_object_key

if TYPE_CHECKING:
    from tests.integration.servers.test_pending_message_queue import Api

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_IMAGE = "ghcr.io/example/sandbox@sha256:" + "a" * 64


def _held_members(host: _Host, thread_id: str) -> list[dict[str, Any]]:
    """What the host writes into the checkpoint of a stop now, of each chat it holds."""
    state = host.supervisor.state
    with state.lock:
        held = state.archive_members_locked(state.members[thread_id])
    return [member.model_dump() for member in checkpoint_members(held)]


async def _stop(api: Api, members: list[dict[str, Any]], mark: str = "c", **changes: Any) -> bool:
    """Stop the one sandbox, whose checkpoint records ``members``; whether that covers it."""
    await api.pool.execute(
        "UPDATE agent_sandboxes SET state = 'stopped', sandbox_image_digest = $1", _IMAGE
    )
    group = await api.pool.fetchrow("SELECT * FROM agent_sandboxes")
    checkpoint_id = mark * 32
    receipt = {
        "checkpoint_id": checkpoint_id,
        "sandbox_id": group["id"],
        "generation": group["generation"],
        "container_id": group["container_id"],
        "base_image": _IMAGE,
        "runtime_id": group["runtime_id"],
        "object_key": checkpoint_object_key(
            sandbox_id=group["id"], generation=group["generation"], checkpoint_id=checkpoint_id
        ),
        "version_id": "version-1",
        "sha256": "e" * 64,
        "size_bytes": 4096,
        "new_layer_bytes": 2048,
        "layer_count": 3,
        "created_at": datetime.now(UTC).isoformat(),
        "members": members,
        "start_seq": group["start_seq"],
        **changes,
    }
    assert await api.store.sandbox.record_sandbox_checkpoint(
        host=group["host"], thread_id=group["origin_thread_id"], checkpoint=receipt
    )
    covered, unmovable = await api.pool.fetchrow(
        f"SELECT {COVERED_GROUP_SQL}, {UNMOVABLE_GROUP_SQL} FROM agent_sandboxes g"
    )
    assert unmovable is not covered, "every use of the rule agrees"
    return covered


async def _next_turn(api: Api, thread_id: str) -> dict[str, Any]:
    sent = await api.send(thread_id, "carry on")
    assert sent.status_code == 201, sent.text
    return sent.json()["job"]


async def _turn(api: Api, thread_id: str) -> str:
    """The id of the chat's latest turn, which a Fork copies up to."""
    return await api.pool.fetchval(
        "SELECT last_settled_job_id FROM agent_thread_sandbox_memberships WHERE thread_id = $1",
        thread_id,
    )


def _settled(members: list[dict[str, Any]]) -> dict[str, str | None]:
    return {member["thread_id"]: member["last_settled_job_id"] for member in members}


@pytest.mark.parametrize("kind", [{}, {"side_chat": True}, {"rewind": True}], ids=str)
async def test_a_chat_forked_and_left_alone_can_move_with_its_source(
    api: Api, host: _Host, kind: dict[str, bool]
) -> None:
    job = await _settled_chat(api)
    forked = await api.client.post(
        f"/v1/agent/jobs/{job['id']}/fork",
        headers={"Idempotency-Key": "one"},
        json={"workspace": "shared", **kind},
    )
    assert forked.status_code == 201, forked.text
    child = forked.json()["thread_id"]

    members = _held_members(host, job["thread_id"])

    assert _settled(members) == {job["thread_id"]: job["id"], child: None}
    assert await _stop(api, members)
    source_host = await api.pool.fetchval("SELECT host FROM agent_sandboxes")
    assert await api.store.host_pool.remove_host(host=source_host) == "ok"
    assert await api.pool.fetchval("SELECT state FROM agent_sandboxes") == "cold"


async def test_a_fork_of_a_fork_left_alone_can_move(api: Api, host: _Host) -> None:
    job = await _settled_chat(api)
    child = await _forked(api, job, "one")
    grandchild = await _forked(api, {"id": await _turn(api, child)}, "two")

    members = _held_members(host, job["thread_id"])

    assert _settled(members)[grandchild] is None
    assert await _stop(api, members)
    untold = [{**m, "last_settled_job_id": None} if m["thread_id"] == child else m for m in members]
    assert await _stop(api, untold, "d"), "nor need the host know the first Fork's turn"


async def test_a_turn_a_fork_ran_must_be_in_the_checkpoint(api: Api, host: _Host) -> None:
    job = await _settled_chat(api)
    child = await _forked(api, job, "one")
    before = _held_members(host, job["thread_id"])
    turn = await _next_turn(api, child)
    api._sandboxes[child] = await api.store.sandbox.thread_sandbox(thread_id=child)
    await api.run(turn)

    assert not await _stop(api, before)
    native = await api.pool.fetchval(
        "SELECT native_session_id FROM agent_thread_sandbox_memberships WHERE thread_id = $1", child
    )
    same_session = [
        {**m, "native_session_id": native} if m["thread_id"] == child else m for m in before
    ]
    assert not await _stop(api, same_session, "d"), "the turn decides, whatever the session"
    named = [
        {**m, "last_settled_job_id": turn["id"]} if m["thread_id"] == child else m for m in before
    ]
    assert await _stop(api, named, "e")


async def test_a_turn_the_source_ran_after_the_fork_must_be_in_the_checkpoint(
    api: Api, host: _Host
) -> None:
    job = await _settled_chat(api)
    await _forked(api, job, "one")
    before = _held_members(host, job["thread_id"])
    turn = await _next_turn(api, job["thread_id"])
    await api.run(turn)

    assert not await _stop(api, before)
    unknown = [
        {**m, "last_settled_job_id": None} if m["thread_id"] == job["thread_id"] else m
        for m in before
    ]
    assert not await _stop(api, unknown, "d"), "the source is no Fork"
    named = [
        {**m, "last_settled_job_id": turn["id"]} if m["thread_id"] == job["thread_id"] else m
        for m in before
    ]
    assert await _stop(api, named, "e")


async def test_a_checkpoint_without_the_fork_or_with_another_session_does_not_cover_it(
    api: Api, host: _Host
) -> None:
    job = await _settled_chat(api)
    child = await _forked(api, job, "one")
    members = _held_members(host, job["thread_id"])

    assert not await _stop(api, [m for m in members if m["thread_id"] != child])
    other = [
        {**m, "native_session_id": "another"} if m["thread_id"] == child else m for m in members
    ]
    assert not await _stop(api, other, "d")


@pytest.mark.parametrize(
    "moved", ["generation = generation + 1", "container_id = 'container-moved'"]
)
async def test_a_fork_is_untouched_only_in_the_container_it_was_made_in(
    api: Api, host: _Host, moved: str
) -> None:
    """After a move the host has been told every chat's turn, so none may be missing."""
    job = await _settled_chat(api)
    await _forked(api, job, "one")
    members = _held_members(host, job["thread_id"])
    await api.pool.execute(f"UPDATE agent_sandboxes SET {moved}")

    assert not await _stop(api, members)
