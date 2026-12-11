"""Real HTTP: the hosts that ask for the configuration within a second share one read.

Every host asks for the configuration in force every five seconds while a run
is in force and every thirty otherwise, and each ask read the control row and
its run. The main API now keeps one read for a second
(:class:`~cloud_agent.application.profiling_control.PolicySnapshots`): what
these tests pin is that the asks really share it, that a Start or a Stop this
process takes reaches the very next ask, and that nothing older or failed is
ever shared.

The routers, their dependencies and the transport are real; storage is the
in-memory control capability the exchange's own tests use, counting its reads.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from tests.servers.test_profiling_control_api import (  # noqa: F401
    ADMIN,
    HOST,
    _default_admin_mode,
    _FakeControl,
    _FakeStorage,
)

from cloud_agent.api import admin_profiling_control, host_profiling
from cloud_agent.application.profiling_control import (
    POLICY_SNAPSHOT_MAX_AGE_S,
    PolicySnapshots,
    ProfilingControlService,
)

POLICY = "/v1/agent/hosts/profiling-policy"
START = {
    "request_id": "start-1",
    "expected_revision": 0,
    "operations": ["files.open"],
    "target": {},
    "duration_seconds": 600,
}


class _Clock:
    """A monotonic clock the test moves by hand."""

    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


class _CountedControl(_FakeControl):
    """The control capability, counting the reads a host's ask makes.

    A read sees the row as it stood when the read began. ``held``, when set,
    keeps each read waiting until it is set; ``fail`` makes the next read raise.
    """

    def __init__(self) -> None:
        super().__init__()
        self.reads = 0
        self.held: asyncio.Event | None = None
        self.fail = False

    async def get_control_state(self, *, deployment: str) -> dict[str, Any] | None:
        self.reads += 1
        row = await super().get_control_state(deployment=deployment)
        seen = None if row is None else dict(row)
        if self.held is not None:
            await self.held.wait()
        if self.fail:
            self.fail = False
            raise RuntimeError("the database went away")
        return seen


def _storage() -> _FakeStorage:
    storage = _FakeStorage()
    storage.profiling_control = _CountedControl()
    return storage


def _app(storage: _FakeStorage, clock: _Clock) -> FastAPI:
    """The main API's two ends of the decision, sharing one process's read."""
    app = FastAPI()
    app.include_router(host_profiling.router)
    app.include_router(admin_profiling_control.router)
    app.state.storage = storage
    app.state.host_policy_snapshots = PolicySnapshots(clock=clock)

    async def _authenticate() -> dict[str, Any]:
        return {"host": HOST, "status": "online"}

    app.dependency_overrides[host_profiling.authenticate_host] = _authenticate
    return app


def _reads(storage: _FakeStorage) -> int:
    return storage.profiling_control.reads


def test_the_hosts_that_ask_within_a_second_share_one_read() -> None:
    storage = _storage()
    clock = _Clock()
    with TestClient(_app(storage, clock)) as client:
        answers = [client.post(POLICY, json={}).json() for _ in range(5)]
        assert _reads(storage) == 1, "five hosts asked within the second; one read answers them"
        clock.now += POLICY_SNAPSHOT_MAX_AGE_S - 0.01
        client.post(POLICY, json={})
        assert _reads(storage) == 1
        clock.now += 0.01
        answers.append(client.post(POLICY, json={}).json())
        assert _reads(storage) == 2, "a read a second old is read again"
    assert {answer["revision"] for answer in answers} == {0}
    # Shared is the database's answer, not the time: each ask states its own.
    assert all("server_time" in answer for answer in answers)


async def test_asks_that_arrive_while_the_read_is_in_flight_wait_for_it() -> None:
    storage = _storage()
    storage.profiling_control.held = asyncio.Event()
    app = _app(storage, _Clock())
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as http:
        asks = [asyncio.ensure_future(http.post(POLICY, json={})) for _ in range(10)]
        while _reads(storage) < 1:
            await asyncio.sleep(0)
        for _ in range(20):
            await asyncio.sleep(0)
        assert _reads(storage) == 1, "nine asks joined the one read in flight"
        storage.profiling_control.held.set()
        answers = await asyncio.gather(*asks)
    assert [answer.status_code for answer in answers] == [200] * 10
    assert _reads(storage) == 1


def test_a_start_or_stop_this_process_takes_reaches_the_next_ask() -> None:
    """The operator's own change is never served from a read taken before it."""
    storage = _storage()
    clock = _Clock()
    with TestClient(_app(storage, clock), headers=ADMIN) as client:
        before = client.post(POLICY, json={}).json()
        assert (before["revision"], before["run"]) == (0, None)
        started = client.post("/admin/agent/profiling-runs", json=START)
        assert started.status_code == 201, started.text
        during = client.post(POLICY, json={}).json()
        stopped = client.post(
            f"/admin/agent/profiling-runs/{started.json()['run_id']}/stop",
            json={"request_id": "stop-1"},
        )
        assert stopped.status_code == 200, stopped.text
        after = client.post(POLICY, json={}).json()
    # All within the same second of the shared clock.
    assert during["revision"] == 1
    assert during["run"]["run_id"] == started.json()["run_id"]
    assert (after["revision"], after["run"]) == (2, None)


def test_a_refused_start_keeps_the_shared_read() -> None:
    """It changed nothing, so the hosts have nothing new to read."""
    storage = _storage()
    with TestClient(_app(storage, _Clock()), headers=ADMIN) as client:
        client.post(POLICY, json={})
        refused = client.post("/admin/agent/profiling-runs", json={**START, "expected_revision": 7})
        assert refused.status_code == 409, refused.text
        reads = _reads(storage)
        client.post(POLICY, json={})
    assert _reads(storage) == reads


def test_a_failed_read_is_not_shared() -> None:
    storage = _storage()
    storage.profiling_control.fail = True
    with TestClient(_app(storage, _Clock()), raise_server_exceptions=False) as client:
        failed = client.post(POLICY, json={})
        answered = client.post(POLICY, json={})
    assert failed.status_code == 500
    assert answered.status_code == 200, "the next ask read again rather than share the failure"
    assert _reads(storage) == 2


async def test_a_read_in_flight_when_the_configuration_changes_is_not_shared_after() -> None:
    """It answers the asks that came before the change, and none after it."""
    control = _CountedControl()
    control.held = asyncio.Event()
    service = ProfilingControlService(control=control, deployment="test")
    snapshots = PolicySnapshots(clock=_Clock())
    now = datetime.now(UTC)
    early = asyncio.ensure_future(snapshots.read(service, now=now))
    while control.reads < 1:
        await asyncio.sleep(0)
    control.control["revision"] = 5
    snapshots.invalidate()
    late = asyncio.ensure_future(snapshots.read(service, now=now))
    control.held.set()
    assert (await early)["revision"] == 0
    assert (await late)["revision"] == 5
    assert control.reads == 2, "the ask after the change read for itself"
    await snapshots.read(service, now=now)
    assert control.reads == 2, "and that later read is the one shared now"


async def test_a_read_is_shared_within_its_own_deployment_only() -> None:
    control = _CountedControl()
    snapshots = PolicySnapshots(clock=_Clock())
    now = datetime.now(UTC)
    await snapshots.read(ProfilingControlService(control=control, deployment="a"), now=now)
    await snapshots.read(ProfilingControlService(control=control, deployment="b"), now=now)
    assert control.reads == 2


@pytest.mark.parametrize("snapshots", [False, True])
def test_without_a_shared_read_every_ask_reads(snapshots: bool) -> None:
    """A process that keeps none (the relay, a test app) reads for each ask, as before."""
    storage = _storage()
    app = _app(storage, _Clock())
    if not snapshots:
        app.state.host_policy_snapshots = None
    with TestClient(app) as client:
        for _ in range(3):
            client.post(POLICY, json={})
    assert _reads(storage) == (1 if snapshots else 3)
