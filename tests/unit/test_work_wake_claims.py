"""A host woken for work any host may take answers through its claim.

The claim route reports each answer to the work signal, so the empty claim of
a woken host wakes the next waiting host, and only that one. The signal itself
is ``test_work_signal.py``; the wait route is ``test_host_pool_api.py``.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest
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


async def test_work_any_host_may_take_wakes_one_host_and_its_empty_claim_the_next(
    wait_client, monkeypatch
):
    """One host, then the next, never every waiting one."""
    monkeypatch.setenv("AGENT_SANDBOX_MANAGER_TOKEN", "unit-test-sandbox-manager-secret")
    async_client, store, app = wait_client
    signal = app.state.work_signal
    headers = {host: _enrolled(store, host) for host in ("runner-a", "runner-b")}

    def park(host: str, timeout: float) -> asyncio.Task:
        return asyncio.create_task(
            async_client.post(
                "/v1/agent/worker/wait",
                json={"since": signal.token_for(host), "timeout_seconds": timeout},
                headers=headers[host],
            )
        )

    # runner-a's wait ends sooner, so its claim was due sooner: it is woken.
    first, second = park("runner-a", 10), park("runner-b", 30)
    async with asyncio.timeout(5):
        while not (signal.waiting("runner-a") and signal.waiting("runner-b")):
            await asyncio.sleep(0.01)

    signal.notify()

    assert (await asyncio.wait_for(first, 5)).status_code == 200
    await asyncio.sleep(0.05)
    assert not second.done(), "one host is woken, not every waiting one"

    claimed = await async_client.post(
        "/v1/agent/worker/claim", json={"worker_id": "w1"}, headers=headers["runner-a"]
    )

    assert claimed.status_code == 200 and claimed.json() is None
    assert [claim["host"] for claim in store.claims] == ["runner-a"]
    response = await asyncio.wait_for(second, 5)
    assert response.json() == {"token": signal.token_for("runner-b")}


@pytest.mark.parametrize(
    ("group", "any_host"),
    [
        (None, True),
        ({"state": "restoring", "host": "runner-a"}, True),
        ({"state": "provisioning", "host": "runner-a"}, False),
        ({"state": "running", "host": "runner-a"}, False),
        ({"state": "stopped", "host": "runner-a"}, False),
    ],
    ids=["new-chat", "restored", "provisioning", "running", "stopped"],
)
def test_a_turn_any_host_could_take_has_no_group_yet_or_is_being_restored(group, any_host):
    """What the route reports: a claim of such a turn settles the wake-up it was for."""
    assert worker._any_host_could_take({"id": "ajob_1", "thread_sandbox": group}) is any_host
