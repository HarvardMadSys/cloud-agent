"""A Fork whose chat gets a sandbox of its own: what the database and the host have afterwards.

As in ``test_fork_host_answers``, the routes, the store, the client and the host's supervisor are
the real ones. Docker, the CLIs and the programs in the sandbox are stand-ins.

The database is required (``-m dbtest``); a missing one fails, never skips.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import pytest_asyncio
from tests.integration.servers.test_fork_host_answers import (
    _ENDED,
    _GIVEN_UP,
    _forks,
    _Host,
    _minutes_pass,
    _open_residencies,
)
from tests.integration.servers.test_fork_source_release import (
    _EXPIRE_COORDINATOR_SQL,
    _claimed_next,
    _settled_chat,
)
from tests.integration.servers.test_forked_chat_moves import _held_members
from tests.integration.servers.test_pending_message_queue import api as api
from tests.support.agent_jobs import give_back
from tests.support.copying_manager import CopyingManager

from cloud_agent.application.turns import session_fork
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient
from cloud_agent.storage._sql.hosts import COVERED_GROUP_SQL
from cloud_agent.workers.sandbox_deletion import retire_deleted_session_sandboxes
from cloud_agent_host.member_setup.tree_copy import DiskFull
from cloud_agent_host.supervisor import workspace_copy
from cloud_agent_shared.sandbox_archive_keys import checkpoint_object_key

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from tests.integration.servers.test_pending_message_queue import Api

    from cloud_agent_shared.contract.manager_sessions import SharedForkRequest

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_POINT = "0123456789abcdef"
_IMAGE = "ghcr.io/example/sandbox@sha256:" + "a" * 64


@pytest_asyncio.fixture
async def host(api: Api, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[_Host]:
    """The chat's host, which can copy a workspace."""
    host = _Host(CopyingManager())
    copies = host.supervisor._forks._copies
    monkeypatch.setattr(copies, "_program", lambda *_args, **_request: {"point": _POINT})
    monkeypatch.setattr(copies, "_copy", lambda *_args, **_request: None)
    monkeypatch.setattr(workspace_copy, "free_scratch_bytes", lambda _folder: 10**12)
    async with httpx.AsyncClient(transport=host) as http:
        monkeypatch.setattr(
            sandbox_manager_routing,
            "_client_for",
            lambda _row: SandboxManagerClient("http://sandbox-manager", "secret", client=http),
        )
        yield host
        await host.finish_unread()


async def _chat(api: Api) -> dict[str, Any]:
    """A settled chat on a host that advertises the copy, as every current host does."""
    job = await _settled_chat(api)
    await _host_can_copy(api, True)
    return job


async def _host_can_copy(api: Api, can: bool) -> None:
    change = "|| '[\"workspace-copy-v1\"]'::jsonb" if can else "- 'workspace-copy-v1'"
    await api.pool.execute(
        f"UPDATE agent_runner_hosts SET capabilities = capabilities {change}, status = 'online'"
    )


async def _post(api: Api, job: dict[str, Any], key: str, **kind: Any) -> httpx.Response:
    return await api.client.post(
        f"/v1/agent/jobs/{job['id']}/fork",
        json={"workspace": "own", **kind},
        headers={"Idempotency-Key": key},
    )


async def _forked(api: Api, job: dict[str, Any], key: str = "one", **kind: Any) -> dict[str, Any]:
    response = await _post(api, job, key, **kind)
    assert response.status_code == 201, response.text
    return response.json()


async def _refused(api: Api, job: dict[str, Any], key: str) -> dict[str, str]:
    response = await _post(api, job, key)
    assert response.status_code >= 400, response.text
    return response.json()["detail"]["error"]


async def _sandboxes(api: Api) -> dict[str, dict[str, Any]]:
    """Every sandbox's row, by the chat it was made for."""
    rows = await api.pool.fetch("SELECT * FROM agent_sandboxes")
    return {row["origin_thread_id"]: dict(row) for row in rows}


async def test_the_new_chat_is_the_one_chat_of_a_sandbox_like_its_sources(
    api: Api, host: _Host
) -> None:
    job = await _chat(api)

    forked = await _forked(api, job)

    child, source = forked["thread_id"], job["thread_id"]
    rows = await _sandboxes(api)
    own, original = rows[child], rows[source]
    assert forked["sandbox_id"] == own["id"] != original["id"]
    assert forked["fork_files"] == "now", "no run came after the forked one"
    assert own["container_id"] == f"container-{own['id']}"
    assert (own["state"], own["start_seq"], own["generation"]) == ("running", 1, 1)
    for column in (
        "user_id", "host", "runtime_id", "runtime_version", "sandbox_image_digest",
        "execution_profile", "resident_slot_capacity", "memory_limit", "cpu_limit",
        "disk_limit_mib", "idle_timeout_seconds", "published_base_sha",
    ):  # fmt: skip
        assert own[column] == original[column], column
    for row in (own, original):
        assert row["active_operation_count"] == 0
        assert row["idle_deadline"] is not None
    groups = host.supervisor.state.groups
    assert {name: set(group.members) for name, group in groups.items()} == {
        own["id"]: {child},
        original["id"]: {source},
    }


async def test_both_chats_go_on_each_in_its_own_sandbox(api: Api, host: _Host) -> None:
    job = await _chat(api)
    child = (await _forked(api, job))["thread_id"]

    assert await _claimed_next(api, child)
    assert await _claimed_next(api, job["thread_id"])

    told = await api.store.sandbox.thread_sandbox(thread_id=child)
    assert told is not None
    assert told["origin_thread_id"] == child
    assert [member["thread_id"] for member in told["group_members"]] == [child]
    assert told["last_settled_job_id"] is not None, "its first run must find the copied files"


async def test_the_slot_in_the_original_is_free_again(api: Api, host: _Host) -> None:
    """More Forks than a sandbox has slots, and none of them uses one up."""
    job = await _chat(api)
    capacity = await api.pool.fetchval("SELECT resident_slot_capacity FROM agent_sandboxes")

    for number in range(capacity + 1):
        await _forked(api, job, f"fork-{number}")

    slots = await api.pool.fetch(
        "SELECT DISTINCT target_resident_slot_id AS slot FROM agent_session_forks"
    )
    assert [row["slot"] for row in slots] == [1]


async def test_a_copy_can_be_forked_again(api: Api, host: _Host) -> None:
    job = await _chat(api)
    child = await _forked(api, job)

    grandchild = await _forked(api, child, "two")

    assert len({job["thread_id"], child["thread_id"], grandchild["thread_id"]}) == 3
    assert len(await _sandboxes(api)) == 3


@pytest.mark.parametrize("kind", [{"side_chat": True}, {"workspace": "shared"}], ids=str)
async def test_a_side_chat_and_a_chat_asked_to_share_join_the_original(
    api: Api, host: _Host, kind: dict[str, Any]
) -> None:
    job = await _chat(api)

    forked = await _forked(api, job, **kind)

    assert forked["fork_files"] is None
    assert list(await _sandboxes(api)) == [job["thread_id"]]


async def test_a_fork_is_refused_while_another_chat_works_on_the_files(
    api: Api, host: _Host
) -> None:
    job = await _chat(api)
    peer = (await _forked(api, job, "peer", workspace="shared"))["thread_id"]
    assert await _claimed_next(api, peer)
    await api.pool.execute(
        "UPDATE agent_thread_sandbox_memberships SET active_attempt_id = "
        "(SELECT id FROM agent_attempts WHERE thread_id = $1) WHERE thread_id = $1",
        peer,
    )

    refused = await _refused(api, job, "one")

    assert refused["type"] == "workspace_busy"
    assert await _forks(api) == ["ready"], "nothing was begun"
    assert (await _forked(api, job, "two", workspace="shared"))["thread_id"]


@pytest.mark.parametrize("why", ["older host", "no room"])
async def test_a_host_that_cannot_take_a_copy_refuses_before_anything_is_made(
    api: Api, host: _Host, why: str
) -> None:
    job = await _chat(api)
    if why == "older host":
        await _host_can_copy(api, False)
    else:
        await api.pool.execute("UPDATE agent_runner_hosts SET new_sandbox_error = 'disk is full'")

    assert (await _refused(api, job, "one"))["type"] == "workspace_copy_unavailable"

    assert list(await _sandboxes(api)) == [job["thread_id"]]
    assert host.native_forks == []


async def _sweep(api: Api) -> None:
    """A later pass over the sandboxes whose chats were all deleted."""
    await api.pool.execute("UPDATE agent_sandboxes SET updated_at = NOW() - INTERVAL '2 hours'")
    await retire_deleted_session_sandboxes(api.store)


async def test_a_copy_that_fails_leaves_nothing(
    api: Api, host: _Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = await _chat(api)

    def full(*_args: Any, **_request: Any) -> None:
        raise DiskFull("cp: no space left on device")

    with monkeypatch.context() as failing:
        failing.setattr(host.supervisor._forks._copies, "_copy", full)
        refused = await _refused(api, job, "one")

    assert refused == {
        "type": "native_fork_failed",
        "message": "The disk is too full for a copy of the files. Try again later, or start a new "
        "chat in the same workspace.",
    }
    assert await _forks(api) == ["failed"]
    assert await _open_residencies(api) == 0
    assert set(host.supervisor.state.members) == {job["thread_id"]}
    rows = await _sandboxes(api)
    assert rows[job["thread_id"]]["active_operation_count"] == 0
    (left,) = [row for chat, row in rows.items() if chat != job["thread_id"]]
    assert (left["state"], left["container_id"], left["active_operation_count"]) == (
        "lost",
        None,
        0,
    )
    # The next pass over deleted chats' sandboxes takes the row, and not the original's.
    await _sweep(api)
    rows = await _sandboxes(api)
    assert rows.pop(job["thread_id"])["deletion_state"] == "none"
    assert [row["deletion_state"] for row in rows.values()] == ["pending"]

    await _forked(api, job, "two")
    assert await _claimed_next(api, job["thread_id"])


async def test_a_fork_of_a_full_workspace_says_what_makes_room(api: Api, host: _Host) -> None:
    job = await _chat(api)
    slots = await api.pool.fetchval("SELECT resident_slot_capacity FROM agent_sandboxes")
    for number in range(slots - 1):
        await _forked(api, job, f"beside-{number}", workspace="shared")

    refused = await _refused(api, job, "one")

    assert refused["type"] == "resident_capacity_exhausted"
    assert "Delete one under Side chats in the workspace panel" in refused["message"]


async def test_a_fork_whose_answer_was_lost_is_ended_with_its_sandbox(
    api: Api, host: _Host
) -> None:
    job = await _chat(api)
    host.lose = "answer"

    assert await _refused(api, job, "one") == _ENDED

    assert set(host.supervisor.state.members) == {job["thread_id"]}
    assert list(host.supervisor.state.groups) == [
        (await _sandboxes(api))[job["thread_id"]]["id"],
    ]
    await _forked(api, job, "two")
    assert await _forks(api) == ["failed", "ready"]


async def test_a_repeated_request_finds_the_sandbox_whose_answer_was_lost(
    api: Api, host: _Host
) -> None:
    job = await _chat(api)
    host.lose, host.control_plane_dies = "answer", True
    with pytest.raises(Exception, match=""):
        await _post(api, job, "one")
    made = {name: group.inspection for name, group in host.supervisor.state.groups.items()}
    await api.pool.execute(_EXPIRE_COORDINATOR_SQL)

    child = (await _forked(api, job))["thread_id"]

    assert len(host.native_forks) == 1
    own = (await _sandboxes(api))[child]
    assert own["container_id"] == made[own["id"]].container_id


async def test_a_sandbox_left_by_a_host_that_never_answered_is_removed_like_any_other(
    api: Api, host: _Host
) -> None:
    job = await _chat(api)
    host.lose, host.refuses_to_end = "answer", "timeout"
    assert await _refused(api, job, "one") == _GIVEN_UP
    await _minutes_pass(api, 20)

    (failed,) = await api.store.session_fork.reap_stalled_session_forks()

    assert failed["recovery_action"] == "cleanup"
    rows = await _sandboxes(api)
    (left,) = [row for chat, row in rows.items() if chat != job["thread_id"]]
    assert left["active_operation_count"] == 0
    # The host reports the container it still holds, which is an orphan to stop and delete.
    (answer,) = await api.store.sandbox.reconcile_thread_sandbox_observations(
        host=left["host"],
        observations=[
            {
                "sandbox_id": left["id"],
                "thread_id": left["origin_thread_id"],
                "container_id": "container-left",
                "sandbox_generation": 1,
                "running": True,
                "members": [],
            }
        ],
    )
    assert answer == "stopping"
    await api.pool.execute("UPDATE agent_sandboxes SET state = 'stopped' WHERE id = $1", left["id"])
    await _sweep(api)
    rows = await _sandboxes(api)
    assert rows[left["origin_thread_id"]]["deletion_state"] == "pending"
    assert rows[job["thread_id"]]["deletion_state"] == "none"


async def test_a_report_during_the_copy_does_not_stop_the_new_sandbox(
    api: Api, host: _Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = await _chat(api)
    fork = session_fork.fork_session
    states: list[str] = []

    async def reported(
        manager: SandboxManagerClient, source: str, asked: SharedForkRequest, *, plugins: bool
    ) -> dict[str, Any]:
        receipt = await fork(manager, source, asked, plugins=plugins)
        await api.store.sandbox.reconcile_thread_sandbox_observations(
            host="runner-a",
            observations=[
                {
                    "sandbox_id": receipt["copy"]["sandbox_id"],
                    "thread_id": asked.target_thread_id,
                    # An earlier container, from a request that was cut off.
                    "container_id": "container-earlier",
                    "sandbox_generation": 1,
                    "running": True,
                    "members": [],
                }
            ],
        )
        states.append((await _sandboxes(api))[asked.target_thread_id]["state"])
        return receipt

    monkeypatch.setattr(session_fork, "fork_session", reported)

    child = (await _forked(api, job))["thread_id"]

    assert states and states[0] not in {"stopping", "stopped", "lost"}
    own = (await _sandboxes(api))[child]
    assert (own["state"], own["container_id"]) == ("running", f"container-{own['id']}")


async def test_a_copy_left_alone_can_move_to_another_host(api: Api, host: _Host) -> None:
    """Its checkpoint cannot name a settled turn, since the host was never told of one."""
    job = await _chat(api)
    child = (await _forked(api, job))["thread_id"]
    members = _held_members(host, child)
    assert [member["last_settled_job_id"] for member in members] == [None]
    await api.pool.execute(
        "UPDATE agent_sandboxes SET state = 'stopped', sandbox_image_digest = $1 "
        "WHERE origin_thread_id = $2",
        _IMAGE,
        child,
    )
    own = (await _sandboxes(api))[child]
    checkpoint_id = "c" * 32
    assert await api.store.sandbox.record_sandbox_checkpoint(
        host=own["host"],
        thread_id=child,
        checkpoint={
            "checkpoint_id": checkpoint_id,
            "sandbox_id": own["id"],
            "generation": 1,
            "container_id": own["container_id"],
            "base_image": _IMAGE,
            "runtime_id": own["runtime_id"],
            "object_key": checkpoint_object_key(
                sandbox_id=own["id"], generation=1, checkpoint_id=checkpoint_id
            ),
            "version_id": "version-1",
            "sha256": "e" * 64,
            "size_bytes": 4096,
            "new_layer_bytes": 2048,
            "layer_count": 3,
            "created_at": datetime.now(UTC).isoformat(),
            "members": members,
            "start_seq": own["start_seq"],
        },
    )

    assert await api.pool.fetchval(
        f"SELECT {COVERED_GROUP_SQL} FROM agent_sandboxes g WHERE g.id = $1", own["id"]
    )


async def test_an_earlier_turn_brings_the_files_saved_before_the_next(
    api: Api, host: _Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = await _chat(api)
    sent = await api.send(job["thread_id"], "carry on")
    later = sent.json()["job"]
    await api.run(later)
    await api.pool.execute(
        "UPDATE agent_jobs SET files_point = $2 WHERE id = $1", later["id"], _POINT
    )
    asked: list[Any] = []
    monkeypatch.setattr(
        host.supervisor._forks._copies,
        "_program",
        lambda _manager, _spec, command, **request: (
            asked.append((command, request.get("point"))) or {"point": _POINT}
        ),
    )

    earlier = await _forked(api, job)
    latest = await _forked(api, later, "two")

    assert asked == [("capture", None), ("restore", _POINT), ("capture", None)]
    assert (earlier["fork_files"], latest["fork_files"]) == ("then", "now")

    await api.pool.execute("UPDATE agent_jobs SET files_point = NULL")
    assert (await _forked(api, job, "three"))["fork_files"] == "now"


@pytest.mark.parametrize("over", ["in the queue", "handed back", "while it started"])
async def test_a_turn_that_was_over_before_it_began_hides_no_point(
    api: Api, host: _Host, monkeypatch: pytest.MonkeyPatch, over: str
) -> None:
    job = await _chat(api)
    dropped = (await api.send(job["thread_id"], "never mind")).json()["job"]
    if over != "in the queue":
        claim = {**await api.claim(dropped["id"]), "id": dropped["id"]}
    if over == "handed back":
        assert await give_back(api.store, claim)
    if over == "while it started":
        assert await api.store.attempt_commands.transition(
            job_id=dropped["id"],
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            to_state="cancelled",
        )
    else:
        await api.pool.execute(
            "UPDATE agent_jobs SET state = 'cancelled' WHERE id = $1", dropped["id"]
        )
    later = (await api.send(job["thread_id"], "carry on")).json()["job"]
    await api.run(later)
    await api.pool.execute(
        "UPDATE agent_jobs SET files_point = $2 WHERE id = $1", later["id"], _POINT
    )
    monkeypatch.setattr(
        host.supervisor._forks._copies, "_program", lambda *_a, **_r: {"point": _POINT}
    )

    assert (await _forked(api, job))["fork_files"] == "then"


async def test_a_host_that_is_emptied_makes_no_new_sandbox(api: Api, host: _Host) -> None:
    job = await _chat(api)
    await api.pool.execute("UPDATE agent_runner_hosts SET status = 'draining'")

    assert (await _refused(api, job, "one"))["type"] == "native_fork_unavailable"
    assert len(await _sandboxes(api)) == 1


async def test_a_sandbox_that_was_reported_and_then_removed_is_cleaned_up(
    api: Api, host: _Host
) -> None:
    job = await _chat(api)
    host.lose, host.refuses_to_end = "answer", "timeout"
    assert await _refused(api, job, "one") == _GIVEN_UP
    child = next(chat for chat in await _sandboxes(api) if chat != job["thread_id"])
    await api.pool.execute(
        "UPDATE agent_sandboxes SET container_id = 'container-gone' WHERE origin_thread_id = $1",
        child,
    )
    await _minutes_pass(api, 20)

    await api.store.session_fork.reap_stalled_session_forks()
    await _sweep(api)

    assert (await _sandboxes(api))[child]["deletion_state"] == "pending"


async def test_forks_given_up_are_ended_with_their_sandboxes(api: Api, host: _Host) -> None:
    job = await _chat(api)
    host.lose, host.lose_end = "answer", "request"
    assert await _refused(api, job, "one") == _GIVEN_UP
    assert len(host.supervisor.state.groups) == 2

    await api.pool.execute(_EXPIRE_COORDINATOR_SQL)
    await session_fork.end_given_up_forks(api.store)

    assert await _forks(api) == ["failed"]
    assert len(host.supervisor.state.groups) == 1
