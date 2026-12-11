"""Turns no Fork may anchor on: not offered in the job view, and refused if asked for.

Every other rule an anchor meets (settled, succeeded, a shared native session)
still holds for these turns: what refuses them is what they ran on.
"""

from __future__ import annotations

# Imported pytest fixtures are intentionally named by test parameters.
# ruff: noqa: F811
from tests.servers.test_agent_jobs_api import (  # noqa: F401 - shared pytest fixtures
    AsyncClient,
    FakeStorage,
    _api_key_secret,
    _create_job,
    client,
    pytest,
    store,
)

pytestmark = pytest.mark.asyncio


async def test_a_turn_on_its_owners_own_subscription_offers_no_fork_and_refuses_one(
    client: AsyncClient,
    store: FakeStorage,
):
    """A Fork child would need its own sign-in before its CLI could start."""
    job_id = await _create_job(client)
    job = store.jobs[job_id]
    job.update(
        model_connection_id="sub_claude-code",
        state="succeeded",
        native_turn_no=1,
        thread_sandbox={
            "sandbox_id": "asbx_shared",
            "native_fork_capable": True,
            "native_state": "ready",
            "fork_operation_id": None,
            "active_attempt_id": None,
            "last_settled_job_id": job_id,
        },
    )

    detail = await client.get(f"/v1/agent/jobs/{job_id}")
    fork = await client.post(f"/v1/agent/jobs/{job_id}/fork")

    assert detail.json()["native_fork_available"] is False
    assert fork.status_code == 409
    assert fork.json()["detail"]["error"]["type"] == "fork_unsupported"
    assert len(store.jobs) == 1


async def test_a_grok_build_chat_offers_no_fork_and_refuses_one(
    client: AsyncClient,
    store: FakeStorage,
):
    """ACP has no fork: a settled turn with every native fact still is no anchor."""
    job_id = await _create_job(client)
    job = store.jobs[job_id]
    job.update(
        runtime="grok",
        state="succeeded",
        native_turn_no=1,
        thread_sandbox={
            "sandbox_id": "asbx_shared",
            "native_fork_capable": True,
            "native_state": "ready",
            "fork_operation_id": None,
            "active_attempt_id": None,
            "last_settled_job_id": job_id,
        },
    )

    detail = await client.get(f"/v1/agent/jobs/{job_id}")
    fork = await client.post(f"/v1/agent/jobs/{job_id}/fork")

    assert detail.json()["native_fork_available"] is False
    assert fork.status_code == 409
    assert fork.json()["detail"]["error"]["type"] == "fork_unsupported"
    assert len(store.jobs) == 1
