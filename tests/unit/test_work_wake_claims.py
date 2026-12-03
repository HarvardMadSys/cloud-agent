"""A host woken for work any host may take answers through its claim.

The claim route reports each answer to the work signal with the turn it took:
the empty claim of a woken host wakes the next waiting host, and only that one,
and a turn taken closes the change that announced it and nothing else. The
signal itself is ``test_work_signal.py``; the wait route is
``test_host_pool_api.py``.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.observers import open_changes, parked_waits
from tests.unit.test_host_pool_api import wait_client as wait_client

from cloud_agent.api import worker
from cloud_agent.domain.host_pool import hash_secret
from cloud_agent.tokens import mint_host_token

if TYPE_CHECKING:
    from tests.unit.test_host_pool_api import ClaimRecorder


def _enrolled(store: ClaimRecorder, host: str) -> dict[str, str]:
    credential = mint_host_token(host=host)
    store.seed(host, credential_hash=hash_secret(credential), enrolled=True)
    return {"Authorization": f"Bearer {credential}"}


@pytest.fixture()
def claims(wait_client, monkeypatch) -> dict[str, dict[str, Any]]:
    """The turn each host's claim takes; a host not listed finds nothing.

    The hand-over after a claim (tokens, credentials) is other tests' subject:
    here it answers with nothing, so the route stops once it has reported.
    """
    monkeypatch.setenv("AGENT_SANDBOX_MANAGER_TOKEN", "unit-test-sandbox-manager-secret")
    _async_client, store, _app = wait_client
    taken: dict[str, dict[str, Any]] = {}
    recorded = store.claim_job

    async def claim_job(**kwargs: Any) -> dict[str, Any] | None:
        await recorded(**kwargs)
        return taken.pop(kwargs["host"], None)

    async def hand_over_claim(*_args: Any, **_kwargs: Any) -> SimpleNamespace:
        return SimpleNamespace(response=None)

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
    async with asyncio.timeout(5):
        while not all(parked_waits(signal, host) for host in timeouts):
            await asyncio.sleep(0.01)
    return parked


async def _claim(async_client, headers: dict, host: str) -> None:
    answer = await async_client.post(
        "/v1/agent/worker/claim", json={"worker_id": f"{host}-1"}, headers=headers[host]
    )
    assert answer.status_code == 200 and answer.json() is None


async def test_work_any_host_may_take_wakes_one_host_and_its_empty_claim_the_next(
    wait_client, claims
):
    """One host, then the next, never every waiting one."""
    async_client, store, app = wait_client
    signal = app.state.work_signal
    headers = {host: _enrolled(store, host) for host in ("runner-a", "runner-b")}
    # runner-a's wait ends sooner, so its claim was due sooner: it is woken.
    parked = await _park(async_client, signal, headers, {"runner-a": 10, "runner-b": 30})

    signal.notified(":ajob_new")

    assert (await asyncio.wait_for(parked["runner-a"], 5)).status_code == 200
    await asyncio.sleep(0.05)
    assert not parked["runner-b"].done(), "one host is woken, not every waiting one"

    await _claim(async_client, headers, "runner-a")

    assert [claim["host"] for claim in store.claims] == ["runner-a"]
    response = await asyncio.wait_for(parked["runner-b"], 5)
    assert response.json() == {
        "token": signal.token_for("runner-b"),
        "environment": signal.environment_token(),
    }


async def test_a_claim_reports_the_turn_it_took_and_closes_its_change(wait_client, claims):
    """The route passes the claimed job's id: the woken host's turn is taken, no one else is woken."""
    async_client, store, app = wait_client
    signal = app.state.work_signal
    headers = {host: _enrolled(store, host) for host in ("runner-a", "runner-b")}
    parked = await _park(async_client, signal, headers, {"runner-a": 10, "runner-b": 30})
    signal.notified(":ajob_new")
    await asyncio.wait_for(parked["runner-a"], 5)
    claims["runner-a"] = {"id": "ajob_new", "thread_sandbox": None}

    await _claim(async_client, headers, "runner-a")

    assert open_changes(signal) == 0
    await asyncio.sleep(0.05)
    assert not parked["runner-b"].done()
    parked["runner-b"].cancel()


async def test_a_pinned_new_chat_taken_leaves_a_restore_chain_running(wait_client, claims):
    """Review of #1253: a pinned host's new chat is its own work, not any host's.

    Under a placement pin the trigger names the pinned host for a conversation
    with no group (``0129``). Its claim of that chat must not settle a cold
    group's restore, which ignores the pin and is announced to every host: when
    the host woken for the restore finds nothing, the next host is woken.
    """
    async_client, store, app = wait_client
    signal = app.state.work_signal
    hosts = ("runner-a", "runner-b", "runner-pinned")
    headers = {host: _enrolled(store, host) for host in hosts}
    parked = await _park(
        async_client, signal, headers, {"runner-a": 10, "runner-b": 20, "runner-pinned": 30}
    )
    signal.notified(":ajob_restore")
    await asyncio.wait_for(parked["runner-a"], 5)
    signal.notified("runner-pinned")
    await asyncio.wait_for(parked["runner-pinned"], 5)
    claims["runner-pinned"] = {"id": "ajob_pinned_chat", "thread_sandbox": None}

    await _claim(async_client, headers, "runner-pinned")
    await _claim(async_client, headers, "runner-a")

    response = await asyncio.wait_for(parked["runner-b"], 5)
    assert response.json() == {
        "token": signal.token_for("runner-b"),
        "environment": signal.environment_token(),
    }
    assert open_changes(signal) == 1, "the restore is still open"
