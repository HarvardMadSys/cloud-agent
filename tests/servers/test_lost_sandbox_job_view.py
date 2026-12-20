"""A chat whose sandbox group is lost reads as lost, as its follow-ups find it.

A group's checkpoint restores can run out and leave it ``lost`` while its
members' own rows still read ``ready``. Every follow-up of such a chat is
refused (``application.follow_ups``), so the job view says the native session
is lost too, and the web app offers a new task instead of a message box that
cannot send.
"""

from __future__ import annotations

# Imported pytest fixtures are intentionally named by test parameters.
# ruff: noqa: F811
from tests.servers.test_agent_jobs_api import (  # noqa: F401 - shared pytest fixtures
    AsyncClient,
    FakeStorage,
    _api_key_secret,
    _create_job,
    _send,
    client,
    pytest,
    store,
)

pytestmark = pytest.mark.asyncio


def _settled_turn(store: FakeStorage, job_id: str, *, group_state: str) -> None:
    store.jobs[job_id].update(
        state="succeeded",
        native_turn_no=1,
        thread_sandbox={
            "sandbox_id": "asbx_restored",
            "state": group_state,
            "native_fork_capable": True,
            "native_state": "ready",
            "context_status": "live",
            "fork_operation_id": None,
            "active_attempt_id": None,
            "last_settled_job_id": job_id,
        },
    )


async def test_a_lost_group_reads_as_a_lost_session_and_refuses_the_next_message(
    client: AsyncClient,
    store: FakeStorage,
):
    job_id = await _create_job(client)
    _settled_turn(store, job_id, group_state="lost")

    detail = await client.get(f"/v1/agent/jobs/{job_id}")
    follow_up = await _send(client, store, job_id, {"prompt": "Carry on"})

    assert detail.json()["native_state"] == "lost"
    assert detail.json()["native_fork_available"] is False
    assert follow_up.status_code == 409
    assert follow_up.json()["detail"]["error"]["type"] == "sandbox_context_lost"
    assert len(store.jobs) == 1


async def test_a_stopped_group_keeps_its_members_ready_session(
    client: AsyncClient,
    store: FakeStorage,
):
    """A sandbox stopped for inactivity wakes with the next message."""
    job_id = await _create_job(client)
    _settled_turn(store, job_id, group_state="stopped")

    detail = await client.get(f"/v1/agent/jobs/{job_id}")

    assert detail.json()["native_state"] == "ready"
    assert detail.json()["native_fork_available"] is True
