"""A job with one live claim, for the model-credential storage tests.

:func:`live` creates a job for :data:`OWNER` and claims it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from tests.support.agent_jobs import claim_job as _claim, create_job as _create_job

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage


OWNER = "user-1"


async def live(store: Storage, **overrides):
    """A job with one live claim on it, and the claim."""
    job = await _create_job(store, user_id=OWNER, **overrides)
    claim = await _claim(store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None
    return job, claim
