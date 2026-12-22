"""An enrolled host outlives an empty signing key: the real runner client over HTTP.

An administrator clears the key and saves the same one again. The host takes a
401 as its removal and never asks again, so while the key is empty it is
answered 503: it keeps beating and claiming, and works again without a restart.
"""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from tests.unit.test_host_pool_api import ClaimRecorder

from cloud_agent.api import hosts, routes
from cloud_agent.api.deps import get_agent_app_credentials, get_storage
from cloud_agent.domain.host_pool import HOST_ONLINE, hash_secret
from cloud_agent.tokens import ENV_SIGNING_SECRET, mint_host_token
from cloud_agent_host.service import enrollment
from cloud_agent_host.service.host_control import ClaimRefusals, claim_payload

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

_KEY = "host-outage-test-signing-key"
_HOST = "runner-a"


@pytest.fixture()
def control_plane(monkeypatch) -> Iterator[tuple[str, ClaimRecorder, list[int]]]:
    """The host and worker routes on a real port; and each heartbeat's status."""
    monkeypatch.setenv(ENV_SIGNING_SECRET, _KEY)
    monkeypatch.setenv("AGENT_SANDBOX_MANAGER_TOKEN", "host-outage-test-manager-credential")
    store = ClaimRecorder()
    beats: list[int] = []
    app = FastAPI()
    app.include_router(hosts.router)
    app.include_router(routes.router)
    app.dependency_overrides[get_storage] = lambda: store
    app.dependency_overrides[get_agent_app_credentials] = lambda: None

    @app.middleware("http")
    async def note(request: Any, call_next: Any) -> Any:
        response = await call_next(request)
        if request.url.path.endswith("/host/heartbeat"):
            beats.append(response.status_code)
        return response

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_config=None))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    _until(lambda: server.started)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}", store, beats
    server.should_exit = True
    thread.join(timeout=10)


def _until(reached: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 10
    while not reached():
        assert time.monotonic() < deadline, "not reached in 10 s"
        time.sleep(0.01)


def _claim(base_url: str, pool: enrollment.HostHeartbeat) -> Any:
    with httpx.Client() as client:
        return claim_payload(
            base_url=base_url,
            host_credential=pool.credential,
            worker_id="w-1",
            lease_ttl=120,
            client=client,
        )


def test_a_host_beats_through_an_empty_key_and_claims_again_when_it_is_back(
    control_plane, monkeypatch
):
    base_url, store, beats = control_plane
    credential = mint_host_token(host=_HOST)
    store.seed(_HOST, credential_hash=hash_secret(credential), enrolled=True)
    identity = enrollment.HostIdentity(host=_HOST, credential=credential, status=HOST_ONLINE)
    pool = enrollment.HostHeartbeat(base_url=base_url, identity=identity)

    def beat(status: int) -> None:
        """Send the next beat now instead of an interval later."""
        seen = len(beats)
        pool.wake()
        _until(lambda: len(beats) > seen)
        assert beats[-1] == status

    pool.start()
    try:
        _until(lambda: beats == [200])
        assert _claim(base_url, pool) is None
        assert len(store.claims) == 1

        monkeypatch.setenv(ENV_SIGNING_SECRET, "")
        refusals = ClaimRefusals(5.0)
        waits = []
        for _ in range(3):
            beat(503)
            with pytest.raises(httpx.HTTPStatusError) as refused:
                _claim(base_url, pool)
            assert refused.value.response.status_code == 503
            waits.append(refusals.refused(refused.value.response)[0])
        # No faster than the beats, whose interval a refusal leaves alone.
        assert waits == [30.0, 30.0, 30.0]
        assert identity.interval_s == hosts.HEARTBEAT_INTERVAL_S == 30
        assert pool.claimable
        assert not pool.removed.is_set()
        assert len(store.claims) == 1

        monkeypatch.setenv(ENV_SIGNING_SECRET, _KEY)
        beat(200)
        assert _claim(base_url, pool) is None
        assert len(store.claims) == 2
        assert pool.claimable

        # A replaced key is final: this credential will never verify again.
        monkeypatch.setenv(ENV_SIGNING_SECRET, "another-signing-key")
        beat(401)
        _until(pool.removed.is_set)
        assert not pool.claimable
    finally:
        pool.stop()
