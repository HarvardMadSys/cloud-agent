"""Owner scoping and the agent-reported usage of one job, over the real API routes."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.storage import partial_storage
from tests.support.trajectories import attempt, totals

from cloud_agent.api import usage
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import get_storage
from cloud_agent.domain.attempt_totals import TOKEN_COUNTS
from cloud_agent.domain.trajectory import OwnTurn

VERSION = "00000000000000000042.999999"


@pytest.fixture
def own_turn() -> AsyncMock:
    """The owner-scoped read of the turn, which answers None until a test sets the turn."""
    return AsyncMock(return_value=None)


@pytest.fixture
def app(own_turn):
    app = FastAPI()
    app.include_router(usage.router)
    app.dependency_overrides[get_storage] = lambda: partial_storage(
        trajectories=SimpleNamespace(own_turn=own_turn)
    )
    app.dependency_overrides[require_agent_owner] = lambda: {"user_id": "owner"}
    return app


async def _read(app: FastAPI, job_id: str = "ajob_1"):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return await client.get(f"/v1/agent/jobs/{job_id}/usage")


@pytest.mark.asyncio
async def test_usage_is_what_the_agent_reported_and_nothing_else(app, own_turn):
    """Each attempt's report counts once; there is no cost, ledger or conversation total."""
    reported = totals(input_tokens=100, output_tokens=10, cache_read_tokens=80)
    ran = [attempt(id=number, totals=reported) for number in (10, 11)]
    own_turn.return_value = OwnTurn(ran, model_connection_id=None, version=VERSION)

    response = await _read(app)

    assert response.status_code == 200
    assert response.json() == {
        "runtime": {
            "input_tokens": 200,
            "output_tokens": 20,
            "cache_read_tokens": 160,
            # Not reported, so unknown rather than zero.
            "cache_write_tokens": None,
            "reasoning_tokens": None,
            "prompt_tokens": None,
        },
        # Whose connection the turn ran on; this one named none.
        "source": None,
        "version": VERSION,
    }
    own_turn.assert_awaited_once_with("ajob_1", user_id="owner")


@pytest.mark.asyncio
async def test_a_turn_that_is_not_the_owners_is_absent(app, own_turn):
    response = await _read(app, "ajob_other")
    assert response.status_code == 404
    # The read itself is owner-scoped: it refuses by answering None.
    own_turn.assert_awaited_once_with("ajob_other", user_id="owner")


@pytest.mark.asyncio
@pytest.mark.parametrize("ran", [[], [attempt(totals=None)]], ids=["not started", "no events"])
async def test_a_job_whose_agent_reported_nothing_has_no_counts(app, own_turn, ran):
    """No report is unknown: never zero, never a promise of one."""
    own_turn.return_value = OwnTurn(ran, model_connection_id=None, version=VERSION)
    response = await _read(app)
    assert response.status_code == 200
    assert response.json()["runtime"] == dict.fromkeys(TOKEN_COUNTS)
