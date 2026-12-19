"""Real PostgreSQL behaviour of the models owners' own sign-ins offer.

A host's report replaces the job owner's list for that agent, and is heard
only from the attempt holding the live lease of a job on that agent's
subscription. Each owner reads only their own lists.
"""

from __future__ import annotations

import pytest
from tests.support.agent_jobs import claim_job, create_job
from tests.support.model_connections import OTHER_OWNER_ID, OWNER_ID, admit_owner

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _running_turn(store, *, owner=OWNER_ID, runtime="codex", source=None) -> dict:
    """One claimed turn of ``owner`` on ``runtime``'s subscription, or on ``source``."""
    await admit_owner(store, owner)
    job = await create_job(
        store,
        user_id=owner,
        runtime=runtime,
        model="model-a",
        model_connection_id=source or f"sub_{runtime}",
    )
    claim = await claim_job(store, worker_id=f"worker-{job['id']}", lease_ttl_seconds=60)
    assert claim is not None and claim["id"] == job["id"]
    return claim


async def _record(store, claim, models, *, runtime="codex") -> bool:
    return await store.subscription_models.record_listed_models(
        job_id=claim["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        runtime=runtime,
        models=models,
    )


async def test_each_report_replaces_the_owners_list_for_that_agent(job_store):
    claim = await _running_turn(job_store)
    listed = job_store.subscription_models
    assert await listed.listed_models(user_id=OWNER_ID) == {}
    assert await _record(job_store, claim, ["gpt-6.2-sol", "gpt-6-luna"]) is True
    assert await _record(job_store, claim, ["gpt-6.1-sol"]) is True
    grok = await _running_turn(job_store, runtime="grok")
    assert await _record(job_store, grok, ["grok-4.7"], runtime="grok") is True
    assert await listed.listed_models(user_id=OWNER_ID) == {
        "codex": ("gpt-6.1-sol",),
        "grok": ("grok-4.7",),
    }
    assert await listed.listed_models(user_id=OTHER_OWNER_ID) == {}


async def test_only_the_lease_holding_attempt_of_that_agents_subscription_is_heard(job_store):
    claim = await _running_turn(job_store)
    stale = {**claim, "lease_generation": claim["lease_generation"] + 1}
    assert await _record(job_store, stale, ["gpt-6"]) is False
    assert await _record(job_store, {**claim, "id": "ajob_other"}, ["gpt-6"]) is False
    # A job on another agent's subscription, or on a model connection, lists nothing.
    assert await _record(job_store, claim, ["grok-4.7"], runtime="grok") is False
    keyed = await _running_turn(job_store, owner=OTHER_OWNER_ID, source="mconn_" + "0" * 32)
    assert await _record(job_store, keyed, ["gpt-6"]) is False
    assert await job_store.subscription_models.listed_models(user_id=OWNER_ID) == {}
    assert await job_store.subscription_models.listed_models(user_id=OTHER_OWNER_ID) == {}
