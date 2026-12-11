"""Real HTTP: an idle host hears of an environment run in a wait's answer, and its claim closes it.

The worker and environment routers, their dependencies and the transport are
real, with the signal the main listener has. Storage is a stand-in that hands
out the runs the test chooses; the writers that announce a run and the listener
are in the ``dbtest`` tier (``test_environment_run_announcements.py``).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.observers import parked_waits

from cloud_agent.api import environments, worker
from cloud_agent.api.deps import get_agent_app_credentials, get_owner_directory, get_storage
from cloud_agent.ports.change_wakes import environment_run_payload
from cloud_agent.workers.work_signal import WorkSignal

HOST = "runner-a"
CLAIM = "/v1/agent/worker/environment-runs/claim"
CLAIM_BODY = {"attestation": {}}
WAIT = "/v1/agent/worker/wait"


def _app(signal: WorkSignal, runs: list[dict[str, Any] | None]) -> tuple[FastAPI, Any]:
    """The two routes, a store that answers environment claims with ``runs`` in turn."""
    repository = SimpleNamespace(
        claim_environment_run=AsyncMock(side_effect=runs),
        fail_environment_preflight=AsyncMock(),
    )
    # The run's owner has lost access, so its preflight fails after the claim.
    owners = SimpleNamespace(
        agent_access=AsyncMock(return_value={"user_id": "alice", "allowed": False})
    )
    app = FastAPI()
    app.include_router(worker.router)
    app.include_router(environments.router)
    app.state.work_signal = signal
    app.dependency_overrides[get_storage] = lambda: SimpleNamespace(environments=repository)
    app.dependency_overrides[get_owner_directory] = lambda: owners
    app.dependency_overrides[get_agent_app_credentials] = lambda: None
    app.dependency_overrides[worker.verify_claiming_host] = lambda: {
        "host": HOST,
        "credential_hash": "hash",
    }
    return app, repository


async def _parked(signal: WorkSignal) -> None:
    """Until the host's wait has reached ``signal`` and parked there.

    A request that is not answered yet may still be on its way through the
    HTTP stack, longer than any fixed sleep on a loaded machine, and a run
    announced before the wait parks wakes nothing.
    """
    async with asyncio.timeout(5):
        while not parked_waits(signal, HOST):
            await asyncio.sleep(0.01)


async def test_an_idle_host_hears_of_a_run_in_its_wait_and_the_claim_that_takes_it_closes_it():
    signal = WorkSignal()
    run = {
        "id": "erun_1",
        "user_id": "alice",
        "repo": "owner/repo",
        "binding_id": "bound",
        "lease_generation": 1,
    }
    app, repository = _app(signal, [None, run])
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        # Its environment claim found nothing, so it is woken for the next run.
        assert (await http.post(CLAIM, json=CLAIM_BODY)).json() is None
        first = (await http.post(WAIT, json={"timeout_seconds": 30})).json()
        parked = asyncio.ensure_future(
            http.post(WAIT, json={"since": first["token"], "timeout_seconds": 30})
        )
        await _parked(signal)
        assert not parked.done()

        signal.notified(environment_run_payload("erun_1"))

        answer = (await asyncio.wait_for(parked, 5)).json()
        assert answer == {"token": first["token"], "environment": signal.environment_token()}
        assert answer["environment"] != first["environment"], "it names the run announced"
        # The claim that takes it closes it, though the run's preflight then fails.
        assert (await http.post(CLAIM, json=CLAIM_BODY)).status_code == 503
        assert signal.environment_token() == first["environment"]
    repository.fail_environment_preflight.assert_awaited_once_with("erun_1", HOST, 1)


async def test_a_host_whose_claim_took_a_run_is_not_woken_for_the_next():
    """It asks again once its run is over."""
    signal = WorkSignal()
    app, _repository = _app(
        signal,
        [
            {
                "id": "erun_1",
                "user_id": "alice",
                "repo": "o/r",
                "binding_id": "b",
                "lease_generation": 1,
            }
        ],
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        await http.post(CLAIM, json=CLAIM_BODY)
        first = (await http.post(WAIT, json={"timeout_seconds": 30})).json()
        parked = asyncio.ensure_future(
            http.post(WAIT, json={"since": first["token"], "timeout_seconds": 0.3})
        )
        # Parked first: a run announced before then wakes nothing either way.
        await _parked(signal)

        signal.notified(environment_run_payload("erun_2"))

        await asyncio.sleep(0.1)
        assert not parked.done()
        answer = (await asyncio.wait_for(parked, 5)).json()
    assert answer == {"token": first["token"], "environment": signal.environment_token()}
