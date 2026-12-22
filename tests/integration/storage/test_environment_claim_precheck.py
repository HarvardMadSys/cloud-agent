"""An empty queue claims back immediately, before the locking transaction."""

import asyncio

import pytest
from tests.support.agent_jobs import (
    SHARED_HOST_CAPABILITIES as _SHARED_HOST_CAPABILITIES,
    shared_claim_attestation as _shared_claim_attestation,
)

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def test_an_empty_queue_answers_before_the_host_row_lock(job_store, job_pool):
    await job_store.host_pool.register_host(
        host="environment-host",
        credential_hash="credential",
        capabilities=[*_SHARED_HOST_CAPABILITIES],
        slots_total=1,
    )
    await job_store.host_pool.record_host_heartbeat(
        host="environment-host",
        capabilities=[*_SHARED_HOST_CAPABILITIES],
        sandbox_image_digest="sha256:shared-image",
    )
    async with (
        job_pool.acquire() as blocker,
        blocker.transaction(),
    ):
        await blocker.execute(
            "SELECT * FROM agent_runner_hosts WHERE host='environment-host' FOR UPDATE"
        )
        claiming = asyncio.ensure_future(
            job_store.environments.claim_environment_run(
                "environment-host", "credential", _shared_claim_attestation()
            )
        )
        await asyncio.sleep(0.3)
        assert claiming.done(), "the empty-queue claim must answer before the host-row lock"
        assert await claiming is None
