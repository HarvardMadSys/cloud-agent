"""How long no host claims a turn again that its host gave back, over the real route and store."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from tests.support.agent_jobs import reserve_shared_chat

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
