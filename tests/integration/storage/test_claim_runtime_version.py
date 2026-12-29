"""Which CLI version a claim stamps on its attempt, and what it reads to know."""

from __future__ import annotations

from typing import Any

import pytest
from tests.support.agent_jobs import (
    claim_job as _claim_job,
    create_job as _create_job,
    shared_claim_attestation as _shared_claim_attestation,
)
from tests.support.follow_ups import append_follow_up
from tests.support.held_claims import recorded
from tests.support.sandbox_restores import settled_stopped_group as _settled_stopped_group

from cloud_agent_shared.shared_protocol import SHARED_SANDBOX_RUNTIME_PINS

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_CHAT_VERSION = "SELECT a.runtime_version"
_PIN = SHARED_SANDBOX_RUNTIME_PINS["claude-code"]
_EARLIER = "2.0.1"


async def _claim(store: Any, **overrides: Any) -> dict[str, Any] | None:
    return await _claim_job(
        store,
        worker_id="w1",
        lease_ttl_seconds=60,
        claim_attestation={
            **_shared_claim_attestation(),
            "sandbox_archive_settings_applied_revision": 1,
        },
        **overrides,
    )


async def test_a_chat_without_a_sandbox_keeps_its_first_version(job_pool, job_store) -> None:
    """Its own, and not the one another chat of the owner runs."""
    job = await _create_job(job_store)
    first = await _claim(job_store)
    assert first is not None and first["runtime_version"] == _PIN
    # As if the hosts had offered another version when the chat started.
    await job_pool.execute(
        "UPDATE agent_attempts SET runtime_version = $2 WHERE id = $1",
        first["attempt_id"],
        _EARLIER,
    )
    assert await job_store.attempt_commands.release_claim(
        job_id=job["id"], attempt_id=first["attempt_id"], retry_after_seconds=0
    )

    again = await _claim(job_store)
    assert again is not None and again["id"] == job["id"]
    assert (again["thread_sandbox"], again["runtime_version"]) == (None, _EARLIER)

    other = await _create_job(job_store)
    fresh = await _claim(job_store)
    assert fresh is not None and fresh["id"] == other["id"]
    assert fresh["runtime_version"] == _PIN


async def test_a_retained_chat_takes_its_sandboxs_version_and_looks_up_no_other(
    job_pool, job_store
) -> None:
    """The claim holds the host's row here, which every claim and heartbeat of it needs."""
    job, group = await _settled_stopped_group(job_pool, job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    # Its attempts say another version than its container has: the container is right.
    await job_pool.execute("UPDATE agent_attempts SET runtime_version = $1", _EARLIER)

    captured: list[Any] = []
    async with recorded(captured) as store:
        claim = await _claim(store, host_credential_hash="runner-a-hash")
    assert claim is not None and claim["id"] == follow_up["id"]
    assert claim["runtime_version"] == group["runtime_version"] != _EARLIER
    assert claim["sandbox_image_digest"] == group["sandbox_image_digest"]
    statements = [entry.query for entry in captured]
    assert any("INSERT INTO agent_attempts" in statement for statement in statements)
    assert not [statement for statement in statements if _CHAT_VERSION in statement]
