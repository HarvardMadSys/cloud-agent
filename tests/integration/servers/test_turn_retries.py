"""How long no host claims a turn again that its host gave back, over the real route and store."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from tests.support.agent_jobs import claim_job, expire_attempt, reserve_shared_chat

from cloud_agent.api import routes
from cloud_agent.api.deps import get_storage
from cloud_agent.storage.assembly import Storage
from cloud_agent.tokens import mint_worker_token

if TYPE_CHECKING:
    import asyncpg

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


@pytest.fixture(autouse=True)
def _token_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "turn-retries-test-secret")


async def _post(store: Storage, claim: dict[str, Any], path: str, body: dict[str, Any]) -> Response:
    """Send what the turn's runner sends."""
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[get_storage] = lambda: store
    token = mint_worker_token(
        job_id=claim["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return await client.post(
            f"/v1/agent/worker/jobs/{claim['id']}/{path}",
            headers={"Authorization": f"Bearer {token}"},
            json=body,
        )


async def _wait_s(pool: asyncpg.Pool, claim: dict[str, Any]) -> float:
    """How long after its release no host claims the queued turn."""
    row = await pool.fetchrow(
        "SELECT j.state, COALESCE(EXTRACT(EPOCH FROM j.claim_retry_at - a.finished_at), 0)::float8"
        " AS wait_s FROM agent_jobs j JOIN agent_attempts a ON a.id = $1 WHERE j.id = a.job_id",
        claim["attempt_id"],
    )
    assert row["state"] == "queued"
    return row["wait_s"]


@pytest.mark.parametrize(
    "reason",
    [
        "control_plane_unavailable",
        "sandbox_manager_timeout",
        "sandbox_stopped",
        "sandbox_out_of_processes",
        "sandbox_busy",
        "sandbox_disk_full",
        "sandbox_restore_failed",
        "sandbox_checkpoint_invalid",
        "source_stopped",
        "launch_failed",
        "a_reason_of_another_release",
    ],
)
@pytest.mark.parametrize(("asked", "wait_s"), [({}, 30), ({"retry_after_seconds": 240}, 240)])
async def test_a_turn_given_back_waits_as_long_as_its_host_asks_for(
    db: asyncpg.Pool, reason: str, asked: dict[str, float], wait_s: float
) -> None:
    store = Storage(db)
    _job, claim, _sandbox = await reserve_shared_chat(store)

    released = await _post(store, claim, "release", {"reason": reason, **asked})

    assert (released.status_code, released.json()) == (200, {"ok": True, "state": "queued"})
    assert await _wait_s(db, claim) == pytest.approx(wait_s, abs=5)


async def _claim_after(
    store: Storage, pool: asyncpg.Pool, claim: dict[str, Any], minutes: float
) -> dict[str, Any]:
    """Claim the queued turn again, as if ``minutes`` had passed since ``claim`` was released."""
    await pool.execute(
        "UPDATE agent_attempts SET finished_at = finished_at - make_interval(secs => $2 * 60.0) "
        "WHERE job_id = $1",
        claim["id"],
        float(minutes),
    )
    await pool.execute("UPDATE agent_jobs SET claim_retry_at = NULL WHERE id = $1", claim["id"])
    again = await claim_job(
        store,
        worker_id="shared-worker",
        lease_ttl_seconds=60,
        host="shared-runner",
        host_credential_hash="test-credential-hash",
    )
    assert again is not None and again["id"] == claim["id"]
    return again


async def _goes_back(store: Storage, claim: dict[str, Any], reason: str) -> bool:
    """Ask as a runner does whose turn could not start."""
    answer = await _post(store, claim, "start-failed", {"reason": reason})
    assert answer.status_code == 200, answer.text
    return answer.json()["goes_back"]


async def test_a_turn_waits_longer_each_time_that_its_sandbox_manager_is_away(
    db: asyncpg.Pool,
) -> None:
    """And fails 15 minutes after the first time, unless the manager was there in between."""
    store, reason = Storage(db), "sandbox_manager_unavailable"
    _job, claim, _sandbox = await reserve_shared_chat(store)
    for wait_s in (30, 60, 120, 240, 240):
        assert await _goes_back(store, claim, reason)
        assert (await _post(store, claim, "release", {"reason": reason})).status_code == 200
        assert await _wait_s(db, claim) == pytest.approx(wait_s, abs=5)
        claim = await _claim_after(store, db, claim, 2)

    assert claim["unserved_seconds"] == pytest.approx(600, abs=30)
    assert await _goes_back(store, claim, reason)
    assert (await _post(store, claim, "release", {"reason": reason})).status_code == 200
    late = await _claim_after(store, db, claim, 5)
    assert not await _goes_back(store, late, reason)

    # Any other reason counts from the first attempt that was served.
    assert await _goes_back(store, late, "sandbox_stopped")

    assert (await _post(store, late, "release", {"reason": "sandbox_busy"})).status_code == 200
    recovered = await _claim_after(store, db, late, 11)
    assert (recovered["unserved_attempts"], recovered["unserved_seconds"]) == (6, 0)
    assert await _goes_back(store, recovered, reason)


@pytest.mark.parametrize(("reason", "last"), [("sandbox_stopped", 3), ("sandbox_busy", None)])
async def test_every_attempt_that_was_served_counts(
    db: asyncpg.Pool, reason: str, last: int | None
) -> None:
    """Whatever ended it: here a lease that expired, and a hand-back for each other reason."""
    store = Storage(db)
    _job, claim, _sandbox = await reserve_shared_chat(store)
    earlier = ["claim_failed", "sandbox_manager_unavailable", "sandbox_out_of_processes"]
    served = 1
    for released_for in earlier:
        assert await _goes_back(store, claim, reason) is (last is None or served < last)
        assert (await _post(store, claim, "release", {"reason": released_for})).status_code == 200
        claim = await _claim_after(store, db, claim, 1)
        served += released_for != "sandbox_manager_unavailable"

    assert (claim["attempt_no"], served) == (4, 3)
    assert await _goes_back(store, claim, reason) is (last is None)


async def test_an_attempts_own_time_is_no_part_of_the_absence(db: asyncpg.Pool) -> None:
    """Its host claims a turn only while the sandbox manager answers."""
    store, reason = Storage(db), "sandbox_manager_unavailable"
    _job, claim, _sandbox = await reserve_shared_chat(store)
    assert (await _post(store, claim, "release", {"reason": reason})).status_code == 200
    claim = await _claim_after(store, db, claim, 5)
    # The attempt has run for eleven minutes since.
    await db.execute(
        "UPDATE agent_attempts SET started_at = started_at - interval '11 minutes', "
        "finished_at = finished_at - interval '11 minutes' WHERE job_id = $1",
        claim["id"],
    )

    assert await _goes_back(store, claim, reason)
    tries = await store.execution_queries.tries_so_far(
        attempt_id=claim["attempt_id"], lease_generation=claim["lease_generation"]
    )

    assert tries is not None
    assert (tries.attempt_no, tries.unserved) == (2, 1)
    assert tries.unserved_s == pytest.approx(300, abs=30)


async def test_the_decision_is_for_the_attempt_that_holds_the_turn(db: asyncpg.Pool) -> None:
    store = Storage(db)
    _job, claim, _sandbox = await reserve_shared_chat(store)
    await expire_attempt(db, store, claim["attempt_id"])

    answer = await _post(store, claim, "start-failed", {"reason": "sandbox_stopped"})

    assert (answer.status_code, answer.json()["detail"]["error"]["type"]) == (409, "lease_lost")
