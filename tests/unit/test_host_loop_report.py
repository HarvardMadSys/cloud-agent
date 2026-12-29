"""What a host reports of its loops, from the sandbox manager to the control plane."""

# ruff: noqa: F811 -- imported pytest fixtures remain parameters
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from tests.support.archive_policy import hooked_supervisor
from tests.support.process_backend import ProcessBackend
from tests.support.supervisor_stand_ins import StandInManager
from tests.unit.test_host_pool_api import (
    _beat,
    _enroll,
    client,  # noqa: F401 - the pytest fixture
)

from cloud_agent_host.loops import HostLoops
from cloud_agent_host.sandbox_manager import create_app
from cloud_agent_host.sandbox_manager_client import (
    HostObservation,
    SandboxManagerClient,
    SandboxManagerError,
)
from cloud_agent_host.service import host_service
from cloud_agent_shared.host_loops import (
    HOST_LOOPS,
    MAX_LOOP_AGE_S,
    SANDBOX_MANAGER_LOOPS,
    read_loop_report,
)

_TOKEN = {"X-Agent-Workspace-Token": "secret"}


def test_a_report_keeps_only_known_loops_with_a_whole_age():
    kept = {"claims": 0, "idle_sweep": MAX_LOOP_AGE_S, "lost_turns": None}
    dropped = {
        "heartbeat": 1,
        "a_loop_of_another_release": 1,
        "network_guard": -1,
        "member_samples": MAX_LOOP_AGE_S + 1,
        "run_recorder": 1.0,
        "checkpoint_retry": "1",
        "terminal_reaper": True,
        "sign_in_reaper": [1],
    }
    assert read_loop_report({**dropped, **kept}) == kept


@pytest.mark.parametrize("value", [None, [], ["claims"], "claims", 1])
def test_what_is_no_report_says_nothing(value):
    assert read_loop_report(value) == {}


def test_a_process_reports_each_loop_whether_or_not_it_ran():
    now = [1000.0]
    loops = HostLoops(clock=lambda: now[0])
    with loops.run("idle_sweep"):
        pass
    with loops.run("lost_turns") as this_pass:
        this_pass.failed("host")
    now[0] += 90.9
    assert loops.report(["idle_sweep", "lost_turns", "run_recorder"]) == {
        "idle_sweep": 90,
        "lost_turns": None,
        "run_recorder": None,
    }
    now[0] += 2.0**40
    assert loops.report(["idle_sweep"]) == {"idle_sweep": MAX_LOOP_AGE_S}


def test_every_loop_of_a_stopping_process_counts_as_passing():
    loops = HostLoops()
    with loops.run("claims") as this_pass:
        this_pass.failed("host")
    assert loops.report(["claims"]) == {"claims": None}
    loops.stopping()
    assert loops.report(["claims"]) == {"claims": 0}
    with loops.run("claims") as this_pass:
        this_pass.failed("host")
    assert loops.report(["claims"]) == {"claims": 0}


@pytest.fixture
def manager(monkeypatch):
    """The runner's client of a sandbox manager whose loops have the record ``manager.loops``."""
    loops = HostLoops()
    app = create_app(
        backend=ProcessBackend(acknowledged_unsafe=True),
        token="secret",
        shared_session_supervisor=hooked_supervisor(StandInManager(), loops=loops),
    )
    app.state.context.loops = loops
    client = SandboxManagerClient("http://testserver", "secret")
    http = TestClient(app, headers=_TOKEN)
    monkeypatch.setattr(client, "_client", http)
    yield SimpleNamespace(observe=client.observe, list=client.list, http=http, loops=loops)
    client.close()


def test_the_answer_a_heartbeat_reads_has_every_loop_of_the_sandbox_manager(manager):
    with manager.loops.run("network_guard"):
        pass
    observed = manager.observe()
    assert observed.sandboxes == manager.list() == []
    assert observed.loops == {**dict.fromkeys(SANDBOX_MANAGER_LOOPS), "network_guard": 0}


def _observing(monkeypatch, answers: list[Any]) -> host_service._HostBeatSandboxManager:
    def observe() -> HostObservation:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    manager = SimpleNamespace(
        observe=observe, confirm_incidents=lambda _confirmed: None, close=lambda: None
    )
    monkeypatch.setattr(host_service, "sandbox_manager_from_env", lambda **_kwargs: manager)
    return host_service._HostBeatSandboxManager()


def test_a_beat_carries_the_sandbox_managers_loops_only_when_it_answered(monkeypatch):
    unreadable = [{"sandbox_id": object(), "members": 1}]
    beat = _observing(
        monkeypatch,
        [
            HostObservation([], {"idle_sweep": 5}),
            SandboxManagerError(503, "away"),
            HostObservation(unreadable, {"idle_sweep": 6}),
        ],
    )
    seen = []
    for _ in range(3):
        host_service._retained_sandbox_heartbeat_rows(beat)
        seen.append(beat.loops)
    beat.close()
    # Rows that cannot be read say nothing about the loops.
    assert seen == [{"idle_sweep": 5}, {}, {"idle_sweep": 6}]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("reported", "stored"),
    [
        ({"claims": 3, "idle_sweep": None}, {"claims": 3, "idle_sweep": None}),
        ({"claims": 3, "idle_sweep": -1, "a_later_loop": 1}, {"claims": 3}),
        ({"claims": True, "idle_sweep": 2**31}, {}),
        (["claims"], {}),
        ("claims", {}),
        (None, "not reported"),
    ],
)
async def test_an_unusable_part_of_a_report_never_refuses_a_heartbeat(client, reported, stored):
    """A refused heartbeat would cost every chat of the host its lease."""
    http, store = client
    credential = await _enroll(http, store)
    response = await _beat(http, credential, host_loops=reported, slots_total=5)
    assert (response.status_code, response.json()["status"]) == (200, "online")
    row = store.rows["runner-a"]
    assert row["slots_total"] == 5
    assert row.get("host_loops", "not reported") == stored


@pytest.mark.asyncio
async def test_a_control_plane_ignores_a_part_of_a_heartbeat_that_it_does_not_know(client):
    http, store = client
    response = await _beat(http, await _enroll(http, store), a_later_report={"claims": 1})
    assert (response.status_code, response.json()["status"]) == (200, "online")


def test_every_name_a_host_may_report_is_one_loop():
    assert len(set(HOST_LOOPS)) == len(HOST_LOOPS) == 9
