"""A host woken for work any host may take answers through its claim."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.observers import open_changes, parked_waits
from tests.unit.test_host_pool_api import wait_client as wait_client

from cloud_agent.api import worker
from cloud_agent.domain.host_pool import hash_secret
from cloud_agent.schemas.workers import WorkerClaimResponse
from cloud_agent.tokens import mint_host_token
from cloud_agent.workers.stop_notice import STOP_NOTICE

if TYPE_CHECKING:
    from tests.unit.test_host_pool_api import ClaimRecorder


def _enrolled(store: ClaimRecorder, host: str, **row: Any) -> dict[str, str]:
    credential = mint_host_token(host=host)
    store.seed(host, credential_hash=hash_secret(credential), enrolled=True, **row)
    return {"Authorization": f"Bearer {credential}"}


@pytest.fixture()
def claims(wait_client, monkeypatch) -> dict[str, dict[str, Any]]:
    """The turn each host's claim takes; a host not listed finds nothing."""
    _async_client, store, _app = wait_client
    taken: dict[str, dict[str, Any]] = {}
    recorded = store.claim_job

    async def claim_job(**kwargs: Any) -> dict[str, Any] | None:
        await recorded(**kwargs)
        return taken.pop(kwargs["host"], None)

    async def hand_over_claim(_store: Any, claim: Any, **_kwargs: Any) -> WorkerClaimResponse:
        return WorkerClaimResponse(
            job_id=claim["id"],
            thread_id="athr_1",
            attempt_id=1,
            attempt_no=1,
            repo=None,
            task_prompt="x",
            runtime="claude-code",
            model="m",
            worker_token="t",
        )

    monkeypatch.setattr(store, "claim_job", claim_job)
    monkeypatch.setattr(worker, "hand_over_claim", hand_over_claim)
    return taken


async def _park(async_client, signal, headers: dict, timeouts: dict[str, float]) -> dict:
    """Park each host's wait over HTTP, and return once all of them are parked."""
    parked = {
        host: asyncio.create_task(
            async_client.post(
                "/v1/agent/worker/wait",
                json={"since": signal.token_for(host), "timeout_seconds": timeout},
                headers=headers[host],
            )
        )
        for host, timeout in timeouts.items()
    }
    async with asyncio.timeout(20):
        while not all(parked_waits(signal, host) for host in timeouts):
            await asyncio.sleep(0.01)
    return parked


async def _claim(async_client, headers: dict, host: str, *, takes: str | None = None) -> None:
    answer = await async_client.post(
        "/v1/agent/worker/claim",
        json={"worker_id": f"{host}-1", "attestation": {}},
        headers=headers[host],
    )
    assert answer.status_code == 200
    assert (answer.json() or {}).get("job_id") == takes


async def test_work_any_host_may_take_wakes_one_host_and_its_empty_claim_the_next(
    wait_client, claims
):
    """One host, then the next, never every waiting one."""
    async_client, store, app = wait_client
    signal = app.state.services.work_signal
    headers = {host: _enrolled(store, host) for host in ("runner-a", "runner-b")}
    # runner-a's wait ends sooner, so its claim was due sooner: it is woken.
    parked = await _park(async_client, signal, headers, {"runner-a": 26, "runner-b": 30})

    signal.notified(":ajob_new")

    assert (await asyncio.wait_for(parked["runner-a"], 20)).status_code == 200
    await asyncio.sleep(0.05)
    assert not parked["runner-b"].done(), "one host is woken, not every waiting one"

    await _claim(async_client, headers, "runner-a")

    assert [claim["host"] for claim in store.claims] == ["runner-a"]
    response = await asyncio.wait_for(parked["runner-b"], 20)
    assert response.json() == {
        "token": signal.token_for("runner-b"),
        "environment": signal.environment_token(),
    }


@pytest.mark.parametrize(
    ("turns_of_the_large_host", "woken"),
    [(0, "runner-large"), (2, "runner-large"), (4, "runner-small")],
)
async def test_a_new_chat_wakes_the_host_with_the_most_cpus_for_each_turn(
    wait_client, claims, turns_of_the_large_host: int, woken: str
):
    """The large host first, until the turns it runs leave each of them less than the small one."""
    async_client, store, app = wait_client
    signal = app.state.services.work_signal
    headers = {
        "runner-small": _enrolled(store, "runner-small", cpu_logical_count=8),
        "runner-large": _enrolled(
            store, "runner-large", cpu_logical_count=32, slots_used=turns_of_the_large_host
        ),
    }
    # The wait that ends sooner is the other host's.
    timeouts = {host: 26 + 4 * (host == woken) for host in headers}
    parked = await _park(async_client, signal, headers, timeouts)

    signal.notified(":ajob_new")

    assert (await asyncio.wait_for(parked.pop(woken), 20)).status_code == 200
    await asyncio.sleep(0.05)
    [other] = parked.values()
    assert not other.done()
    other.cancel()


async def test_a_claim_reports_the_turn_it_took_and_closes_its_change(wait_client, claims):
    """The route passes the claimed job's id: the woken host's turn is taken, no one else is woken."""
    async_client, store, app = wait_client
    signal = app.state.services.work_signal
    headers = {host: _enrolled(store, host) for host in ("runner-a", "runner-b")}
    parked = await _park(async_client, signal, headers, {"runner-a": 26, "runner-b": 30})
    signal.notified(":ajob_new")
    await asyncio.wait_for(parked["runner-a"], 20)
    claims["runner-a"] = {"id": "ajob_new", "thread_sandbox": None}

    await _claim(async_client, headers, "runner-a", takes="ajob_new")

    assert open_changes(signal) == 0
    await asyncio.sleep(0.05)
    assert not parked["runner-b"].done()
    parked["runner-b"].cancel()


async def test_a_pinned_new_chat_taken_leaves_a_restore_chain_running(wait_client, claims):
    """Review of #1253: a pinned host's new chat is its own work, not any host's."""
    async_client, store, app = wait_client
    signal = app.state.services.work_signal
    hosts = ("runner-a", "runner-b", "runner-pinned")
    headers = {host: _enrolled(store, host) for host in hosts}
    parked = await _park(
        async_client, signal, headers, {"runner-a": 26, "runner-b": 28, "runner-pinned": 30}
    )
    signal.notified(":ajob_restore")
    await asyncio.wait_for(parked["runner-a"], 20)
    signal.notified("runner-pinned")
    await asyncio.wait_for(parked["runner-pinned"], 20)
    claims["runner-pinned"] = {"id": "ajob_pinned_chat", "thread_sandbox": None}

    await _claim(async_client, headers, "runner-pinned", takes="ajob_pinned_chat")
    await _claim(async_client, headers, "runner-a")

    response = await asyncio.wait_for(parked["runner-b"], 20)
    assert response.json() == {
        "token": signal.token_for("runner-b"),
        "environment": signal.environment_token(),
    }
    assert open_changes(signal) == 1, "the restore is still open"


async def test_a_waiting_host_is_told_when_the_process_stops(wait_client) -> None:
    """With an error, after which a host pauses. After an answer it would claim at once."""
    async_client, store, app = wait_client
    signal = app.state.services.work_signal
    headers = {"runner-a": _enrolled(store, "runner-a")}
    parked = await _park(async_client, signal, headers, {"runner-a": 30})

    STOP_NOTICE.give()
    answer = await asyncio.wait_for(parked["runner-a"], 20)

    assert answer.status_code == 503
    assert answer.json()["detail"]["error"]["type"] == "stopping"
    assert not parked_waits(signal, "runner-a")
