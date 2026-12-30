"""A resident start ends before the runner stops waiting for it, whatever holds it."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import asdict, replace
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.support.sandbox_manager_stand_ins import session_descriptor
from tests.support.supervisor_stand_ins import (
    StandInManager,
    StandInTransport,
    StandInTransportFactory,
)
from tests.unit.test_live_sessions import _live, _LiveProcess
from tests.unit.test_plugin_installation import _PLUGINS
from tests.unit.test_shared_session_supervisor import _launch, _members, _spec

from cloud_agent_host import session_lifecycle
from cloud_agent_host.cli_connection import SubscriptionBaseUrl
from cloud_agent_host.drivers import DriverError
from cloud_agent_host.resident import resident_transport
from cloud_agent_host.resident.resident_transport import ResidentTransportFactory
from cloud_agent_host.runtimes.live import get_driver
from cloud_agent_host.sandbox_manager_client import SandboxManagerClient
from cloud_agent_host.session_lifecycle import SessionBusy, resident_start_deadline
from cloud_agent_host.supervisor import member_sessions

_WAIT_S = 5.0


class _SilentProcess(_LiveProcess):
    """A CLI that prints ``chatter`` forever, or nothing, and answers no request."""

    def __init__(self, chatter: str = "") -> None:
        super().__init__()
        self._chatter = chatter
        self._gone = threading.Event()

    def lines(self) -> Any:
        while not self._gone.wait(0.001 if self._chatter else _WAIT_S):
            yield self._chatter

    def kill(self) -> None:
        super().kill()
        self._gone.set()

    def stderr_text(self) -> str:
        return "waiting for the network"


def _session(process: _LiveProcess, state_dir: Any, runtime_id: str) -> Any:
    context, _spawned = _live(process, state_dir, "codex")
    if runtime_id == "antigravity":
        context = replace(
            context,
            model_base_url=SubscriptionBaseUrl("https://vendor.example"),
            member_config_dir="/member/home",
            member_login_dir="/member/login",
        )
    return get_driver(runtime_id).launch_live(context)


@pytest.mark.parametrize("runtime_id", ["codex", "pi", "opencode", "kilo", "antigravity"])
@pytest.mark.parametrize("chatter", ["", json.dumps({"method": "noise"})])
def test_a_cli_that_never_answers_is_killed_at_the_deadline(tmp_path, runtime_id, chatter):
    process = _SilentProcess(chatter)
    session = _session(process, tmp_path, runtime_id)
    started = time.monotonic()

    with pytest.raises(DriverError, match=r"did not answer in time.*waiting for the network"):
        session.ensure_started(model="m", reasoning_effort=None, deadline=started + 0.2)

    assert process.killed
    assert time.monotonic() - started < _WAIT_S


def test_a_start_that_is_over_is_not_killed_at_its_deadline(tmp_path):
    process = _LiveProcess()
    process.feed = [json.dumps({"bridge": "ready", "session_id": "session-a"})]
    session = _session(process, tmp_path, "opencode")
    session.ensure_started(model="m", reasoning_effort=None, deadline=time.monotonic() + 0.1)
    time.sleep(0.2)
    assert not process.killed
    assert session.runtime.session_id == "session-a"


def test_a_process_that_exits_first_still_says_so(tmp_path):
    session = _session(_LiveProcess(), tmp_path, "codex")
    with pytest.raises(DriverError, match="exited unexpectedly"):
        session.ensure_started(
            model="m", reasoning_effort=None, deadline=time.monotonic() + _WAIT_S
        )


@pytest.mark.parametrize("plugins", [(), _PLUGINS])
def test_a_start_is_given_up_just_before_the_runner_gives_up(monkeypatch, plugins):
    """The runner's own wait, longer with plugins, less the time an answer takes."""
    waited: list[float] = []

    def answer(request: httpx.Request) -> httpx.Response:
        waited.append(request.extensions["timeout"]["read"])
        return httpx.Response(200, json=asdict(session_descriptor()))

    client = SandboxManagerClient("http://sandbox-manager", "secret")
    client._client.close()
    client._client = httpx.Client(transport=httpx.MockTransport(answer))
    launch = _launch("athr_source", native_session_id="native", slot=0)
    launch = replace(launch, plugins=plugins)
    try:
        client.ensure_shared_resident("athr_source", token="lease", launch=launch)
    finally:
        client.close()
    monkeypatch.setattr(session_lifecycle.time, "monotonic", lambda: 1000.0)
    allowed = resident_start_deadline(plugins=bool(plugins)) - 1000.0
    assert waited == [960.0 if plugins else 180.0]
    assert waited[0] - 15 <= allowed < waited[0]


def test_the_factory_bounds_a_start_nobody_gave_a_deadline(monkeypatch):
    """A Fork opens its source and child without one."""
    seen: list[float | None] = []

    class _Session:
        listed_models = ()
        runtime = SimpleNamespace(session_id="native")

        def ensure_started(self, *, deadline: float | None = None, **_kwargs: Any) -> None:
            seen.append(deadline)

        def process_alive(self) -> bool:
            return True

    driver = SimpleNamespace(launch_resident_live=lambda *_args, **_kwargs: _Session())
    monkeypatch.setattr(resident_transport, "get_driver", lambda _runtime: driver)
    monkeypatch.setattr(resident_transport, "resident_start_deadline", lambda *, plugins: 7.0)
    factory = ResidentTransportFactory(StandInManager())  # type: ignore[arg-type]
    monkeypatch.setattr(factory, "_member_preparation", lambda *_args, **_kwargs: (None, False))
    monkeypatch.setattr(factory, "_prepare_before_launch", lambda *_args: False)
    monkeypatch.setattr(factory, "_launch_context", lambda *_args, **_kwargs: None)
    launch = _launch("athr_source", native_session_id="native", slot=0)
    factory.open(_spec(), launch)
    factory.open(_spec(), launch, deadline=3.0)
    assert seen == [7.0, 3.0]


def test_a_start_waits_for_a_held_turn_lock_only_until_its_deadline(monkeypatch):
    """An earlier start that hangs makes the next one busy, not another held thread."""
    entered, release = threading.Event(), threading.Event()
    deadlines: list[float | None] = []

    class _HeldFactory(StandInTransportFactory):
        def open(
            self, spec: Any, launch: Any, *, deadline: Any = None, **options
        ) -> StandInTransport:
            deadlines.append(deadline)
            entered.set()
            assert release.wait(_WAIT_S)
            return super().open(spec, launch, deadline=deadline, **options)

    supervisor = hooked_supervisor(
        StandInManager(),  # type: ignore[arg-type]
        transport_factory=_HeldFactory(),  # type: ignore[arg-type]
    )
    lease = supervisor.acquire(
        _spec(),
        thread_id="athr_source",
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=True,
        manifest=_members(),
    )
    launch = _launch("athr_source", native_session_id="native-source", slot=0)
    first_deadline = time.monotonic() + _WAIT_S
    given = iter([first_deadline, time.monotonic() + 0.2])
    monkeypatch.setattr(member_sessions, "resident_start_deadline", lambda *, plugins: next(given))
    first = threading.Thread(
        target=supervisor.ensure_resident, args=("athr_source", lease.token, launch)
    )
    first.start()
    try:
        assert entered.wait(_WAIT_S)
        with pytest.raises(SessionBusy, match="still busy"):
            supervisor.ensure_resident("athr_source", lease.token, launch)
    finally:
        release.set()
        first.join(_WAIT_S)
    assert deadlines == [first_deadline]
    member = supervisor.state.members["athr_source"].members["athr_source"]
    assert member.turn_lock.locked() is False
    assert member.resident_state == "live"
