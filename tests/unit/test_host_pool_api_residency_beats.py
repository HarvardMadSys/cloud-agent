"""The residencies a heartbeat extends and releases."""

from __future__ import annotations

from typing import Any

import pytest

# Imported pytest fixtures are intentionally named by test parameters.
# ruff: noqa: F811
from tests.unit.test_host_pool_api import (  # noqa: F401 - shared pytest fixtures
    FakeHostPoolStore,
    _enroll,
    residency_client,
)

from cloud_agent.api import hosts


def _shared_member(thread_id: str, generation: int, resident_state: str) -> dict[str, Any]:
    return {
        "thread_id": thread_id,
        "process_generation": 3,
        "residency_generation": generation,
        "resident_state": resident_state,
    }


def _shared_group(sandbox_id: str, *, running: bool, members: list[dict[str, Any]]) -> dict:
    return {
        "thread_id": members[0]["thread_id"],
        "sandbox_id": sandbox_id,
        "container_id": f"container-{sandbox_id}",
        "generation": 1,
        "activation_generation": 1,
        "running": running,
        "members": members,
    }


async def test_a_stopped_group_releases_each_member_residency_still_open(residency_client):
    """A stopped group stays listed until its chats are deleted; its release happens once."""
    client, store = residency_client
    credential = await _enroll(client, store)
    store.release_answer = True
    store.closed_residencies = {("asbx_stopped", "athr_released", 4)}

    response = await client.post(
        "/v1/agent/host/heartbeat",
        json={
            "retained_sandboxes": [
                _shared_group(
                    "asbx_stopped",
                    running=False,
                    members=[
                        _shared_member("athr_released", 4, "stopped"),
                        # Each open member is released at its own generations.
                        {**_shared_member("athr_source", 7, "stopped"), "process_generation": 11},
                        {**_shared_member("athr_child", 8, "stopped"), "process_generation": 12},
                    ],
                )
            ]
        },
        headers={"Authorization": f"Bearer {credential}"},
    )

    assert response.status_code == 200, response.text
    assert store.release_calls == [
        ("athr_source", 7, "runner-a", 11),
        ("athr_child", 8, "runner-a", 12),
    ]
    assert response.json()["residencies_lost"] == []


async def test_every_live_member_of_a_beat_is_extended_in_one_batch(residency_client):
    client, store = residency_client
    credential = await _enroll(client, store)
    store.beat_extends = {("athr_a", 1), ("athr_b", 2)}

    response = await client.post(
        "/v1/agent/host/heartbeat",
        json={
            "retained_sandboxes": [
                _shared_group(
                    "asbx_one",
                    running=True,
                    members=[
                        _shared_member("athr_a", 1, "live"),
                        # Still launching, or released: neither is beaten.
                        _shared_member("athr_starting", 1, "starting"),
                        _shared_member("athr_never", 0, "live"),
                    ],
                ),
                _shared_group(
                    "asbx_two",
                    running=True,
                    members=[
                        _shared_member("athr_b", 2, "live"),
                        _shared_member("athr_gone", 3, "live"),
                    ],
                ),
            ]
        },
        headers={"Authorization": f"Bearer {credential}"},
    )

    assert response.status_code == 200, response.text
    assert store.beat_batches == [[("athr_a", 1), ("athr_b", 2), ("athr_gone", 3)]]
    assert response.json()["residencies_lost"] == [{"thread_id": "athr_gone", "generation": 3}]
    assert store.release_calls == []


@pytest.mark.parametrize("unusable", ["", "a" * 129], ids=["empty", "too-long"])
async def test_a_member_without_a_usable_name_costs_no_other_chat_its_lease(
    residency_client, unusable: str
):
    client, store = residency_client
    credential = await _enroll(client, store)
    store.beat_extends = {("athr_a", 1), ("athr_b", 2)}

    response = await client.post(
        "/v1/agent/host/heartbeat",
        json={
            "retained_sandboxes": [
                _shared_group(
                    "asbx_one",
                    running=True,
                    members=[
                        _shared_member("athr_a", 1, "live"),
                        _shared_member(unusable, 5, "live"),
                    ],
                ),
                _shared_group(
                    "asbx_two", running=True, members=[_shared_member("athr_b", 2, "live")]
                ),
            ]
        },
        headers={"Authorization": f"Bearer {credential}"},
    )

    assert response.status_code == 200, response.text
    assert store.beat_batches == [[("athr_a", 1), ("athr_b", 2)]]
    assert response.json()["residencies_lost"] == []


async def test_a_failed_residency_beat_is_never_answered_as_lost():
    """The host tears a sandbox down on a lost answer; a database failure is not one."""

    from cloud_agent.schemas.hosts import HostHeartbeatRequest

    store = FakeHostPoolStore()
    store.seed("runner-a", credential_hash="credential-hash", enrolled=True)
    store.fail_beats = True
    body = HostHeartbeatRequest.model_validate(
        {
            "retained_sandboxes": [
                _shared_group(
                    "asbx_one", running=True, members=[_shared_member("athr_a", 1, "live")]
                )
            ]
        }
    )

    with pytest.raises(RuntimeError, match="database unavailable"):
        await hosts.heartbeat_host(
            body,
            host={"host": "runner-a", "credential_hash": "credential-hash"},
            store=store,
        )
    assert store.beat_batches == [[("athr_a", 1)]]
