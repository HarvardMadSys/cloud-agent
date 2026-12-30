"""When the runner's claim loop counts as working: what the host reports as ``claims``."""

# ruff: noqa: F811 -- imported pytest fixtures remain parameters
from __future__ import annotations

import logging
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from tests.support.runner_fakes import SettingsSandboxManager
from tests.unit.test_runner_host_service import (
    FakeHandle,
    FakeHeartbeat,
    _job,
    _queue,
    _serve,
    service,  # noqa: F401 - the pytest fixture
)

from cloud_agent.schemas.workers import WorkerClaimRequest
from cloud_agent_host.loops import HostLoops
from cloud_agent_host.sandbox_manager_client import HostObservation, SandboxManagerError
from cloud_agent_host.service import enrollment, host_service, runner_stop
from cloud_agent_host.service.enrollment import HostHeartbeat
from cloud_agent_host.service.host_control import ClaimUnreachable, claim_payload
from cloud_agent_host.service.host_runtime import (
    LAUNCH_NOT_STARTED,
    LAUNCH_STARTED,
    LAUNCH_UNCERTAIN,
    LaunchResult,
)

if TYPE_CHECKING:
    from collections.abc import Callable

#: How far a scripted sleep moves the clock. Twenty sleeps stop the service.
_SLEEP_S = 100


class _Loops(HostLoops):
    """The runner's loops, and how ``claims`` stood when the service began to stop."""

    def __init__(self, clock: Callable[[], float]) -> None:
        super().__init__(clock=clock)
        self.at_the_end: float | None = None

    def stopping(self) -> None:
        self.at_the_end = self.since_success("claims")
        super().stopping()


@pytest.fixture
def host(service, monkeypatch, caplog):
    """Run the service until it stops; its loops, and the reasons its log gave for failed passes."""
    identity, backend, _released = service
    caplog.set_level(logging.INFO, logger="cloud_agent_host.loops")
    now = [0.0]
    loops = _Loops(lambda: now[0])
    monkeypatch.setattr(host_service, "HostLoops", lambda: loops)
    scripted = time.sleep

    def sleep(seconds: float) -> None:
        now[0] += _SLEEP_S
        scripted(seconds)

    monkeypatch.setattr(time, "sleep", sleep)
    monkeypatch.setattr(host_service, "claim_payload", _nothing_waits)

    def serve(outcome: str = LAUNCH_STARTED) -> None:
        launched = LaunchResult(outcome, FakeHandle(), detail="told by the test")
        assert _serve(backend, launch=lambda _payload: launched) == 0

    return SimpleNamespace(
        identity=identity,
        loops=loops,
        serve=serve,
        reasons=lambda: [
            record.reason
            for record in caplog.records
            if getattr(record, "event", "") == "host_loop_failed" and record.loop == "claims"
        ],
        report=lambda: FakeHeartbeat.last.kwargs["report"](),
    )


def _nothing_waits(**_kwargs: Any) -> None:
    return None


def _raises(error: Exception) -> Callable[..., Any]:
    def claim(**_kwargs: Any) -> Any:
        raise error

    return claim


def _refused() -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "http://control/v1/agent/worker/claim")
    return httpx.HTTPStatusError(
        "refused", request=request, response=httpx.Response(503, request=request)
    )


def test_a_host_that_asks_and_finds_nothing_waiting_works(host):
    host.serve()
    assert host.loops.at_the_end is not None
    assert host.loops.at_the_end <= _SLEEP_S
    assert host.reasons() == []


def test_a_turn_that_its_process_accepted_is_a_success(host, monkeypatch):
    monkeypatch.setattr(host_service, "claim_payload", _queue([_job(1)], stop_after=1))
    host.serve()
    assert host.loops.at_the_end == 0


def test_a_full_host_works(host, monkeypatch):
    monkeypatch.setenv("AGENT_HOST_SLOTS", "2")
    monkeypatch.setattr(host_service, "claim_payload", _queue([_job(1), _job(2)]))
    host.serve()
    assert host.loops.at_the_end is not None
    assert host.loops.at_the_end <= _SLEEP_S, "only the turns it took long ago counted"
    assert host.reasons() == []


@pytest.mark.parametrize("storage", ["", "storage hangs"])
def test_a_draining_host_works_whatever_error_stands(host, monkeypatch, storage):
    """It takes no turn on purpose, and nothing measures anew what the error was about."""
    host.identity.status = "draining"
    monkeypatch.setattr(host_service._HostStatus, "storage_hang", lambda _self: storage)
    monkeypatch.setattr(host_service, "claim_payload", _raises(AssertionError("it asked")))
    host.serve()
    assert host.loops.at_the_end is not None
    assert host.loops.at_the_end <= _SLEEP_S
    assert host.reasons() == []
    assert host.report()["launch_error"] == storage


def test_a_host_that_the_pool_has_not_taken_in_yet_reports_nothing(host):
    host.identity.status = "enrolling"
    host.serve()
    assert (host.loops.at_the_end, host.reasons()) == (None, [])


def test_an_unconfirmed_archive_policy_is_no_success_and_is_not_logged_here(host, monkeypatch):
    """Each heartbeat answer withdraws it for a moment, and the heartbeat logs a refused one."""
    monkeypatch.setattr(FakeHeartbeat, "answers_on_start", False)
    host.serve()
    assert (host.loops.at_the_end, host.reasons()) == (None, [])


@pytest.mark.parametrize("has_room", [True, False], ids=["idle", "full"])
def test_nothing_is_a_success_while_the_host_reports_a_launch_error(host, monkeypatch, has_room):
    monkeypatch.setattr(host_service.TurnPool, "may_claim", lambda _self, _limit: has_room)
    monkeypatch.setattr(host_service._HostStatus, "storage_hang", lambda _self: "storage hangs")
    host.serve()
    assert host.loops.at_the_end is None
    assert set(host.reasons()) == {"launch_error"}
    assert host.report()["launch_error"] == "storage hangs"


@pytest.mark.parametrize(
    ("claim", "reason"),
    [
        (_raises(ClaimUnreachable("no route")), "control_plane_unreachable"),
        (_raises(_refused()), "claim_refused"),
        (_raises(ValueError("broken answer")), "claim_failed"),
    ],
)
def test_a_claim_without_an_answer_is_a_failed_pass(host, monkeypatch, claim, reason):
    monkeypatch.setattr(host_service, "claim_payload", claim)
    host.serve()
    assert host.loops.at_the_end is None
    assert set(host.reasons()) == {reason}


@pytest.mark.parametrize("outcome", [LAUNCH_NOT_STARTED, LAUNCH_UNCERTAIN])
def test_a_turn_that_no_process_accepted_is_a_failed_pass(host, monkeypatch, outcome):
    monkeypatch.setattr(host_service, "claim_payload", _queue([_job(1)], stop_after=1))
    host.serve(outcome)
    assert (host.loops.at_the_end, host.reasons()) == (None, ["turn_not_accepted"])


def test_the_pause_after_turns_that_did_not_start_is_a_failure(host, monkeypatch):
    monkeypatch.setattr(host_service, "claim_payload", _queue([_job(n) for n in range(9)]))
    host.serve(LAUNCH_NOT_STARTED)
    assert host.loops.at_the_end is None
    assert set(host.reasons()) == {"turn_not_accepted", "launch_error"}


def _sandbox_manager_is_away(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(SettingsSandboxManager, "ready", lambda _self: False)


def _runtime_is_unqualified(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(host_service._ClaimLoop, "_refresh_qualification", lambda _self: False)


def _deployment_is_pending(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(host_service, "_shared_live_deployment_ready", lambda _b, _s: False)


@pytest.mark.parametrize(
    ("hold_back", "reason"),
    [
        (_sandbox_manager_is_away, "sandbox_manager_away"),
        (_runtime_is_unqualified, "runtime_unqualified"),
        (_deployment_is_pending, "deployment_not_ready"),
    ],
)
def test_what_holds_the_claims_back_is_a_failed_pass(host, monkeypatch, hold_back, reason):
    hold_back(monkeypatch)
    monkeypatch.setattr(host_service, "claim_payload", _raises(AssertionError("it asked")))
    host.serve()
    assert host.loops.at_the_end is None
    assert set(host.reasons()) == {reason}


class _AnsweredHeartbeat(HostHeartbeat):
    """The host's own heartbeat, answered at once, with each beat on its caller's thread."""

    last: _AnsweredHeartbeat

    def start(self) -> None:
        _AnsweredHeartbeat.last = self
        self.wake()

    def wake(self) -> None:
        self._stop.clear()
        self._run()

    def _wait_for_next_beat(self) -> None:
        self._stop.set()


@pytest.mark.parametrize("returns", [False, True], ids=["stays away", "comes back"])
def test_a_sandbox_manager_that_goes_away_between_two_beats_is_reported(host, monkeypatch, returns):
    """It then cannot confirm the archive settings of the next answer either."""
    manager = SimpleNamespace(away=False, asked=0)
    beats: list[dict[str, Any]] = []
    monkeypatch.setattr(enrollment, "heartbeat", lambda **sent: beats.append(sent))
    monkeypatch.setattr(host_service, "HostHeartbeat", _AnsweredHeartbeat)

    def ready(_self: Any) -> bool:
        manager.asked += manager.away
        if returns and manager.asked > 3:
            manager.away = False
        return not manager.away

    confirm = SettingsSandboxManager.apply_sandbox_archive_settings

    def confirms(self: Any, settings: dict[str, Any]) -> dict[str, int]:
        if manager.away:
            raise SandboxManagerError(503, "away")
        return confirm(self, settings)

    monkeypatch.setattr(SettingsSandboxManager, "ready", ready)
    monkeypatch.setattr(SettingsSandboxManager, "apply_sandbox_archive_settings", confirms)
    claims = []

    def claim(**_kwargs: Any) -> None:
        claims.append(len(beats))
        if len(claims) == 1:
            # The next beat is answered before the loop asks for the sandbox manager again.
            manager.away = True
            _AnsweredHeartbeat.last.wake()

    monkeypatch.setattr(host_service, "claim_payload", claim)
    host.serve()

    assert set(host.reasons()) == {"sandbox_manager_away"}
    told = [beat["launch_error"] for beat in beats if beat["launch_error"]]
    assert told
    assert set(told) == {host_service.SANDBOX_MANAGER_AWAY}
    assert (len(claims) > 1) is returns
    assert host.loops.at_the_end is not None
    assert (host.loops.at_the_end <= _SLEEP_S) is returns
    assert bool(beats[-1]["launch_error"]) is not returns


def test_a_stopping_runner_counts_as_passing_while_its_turns_finish(host, monkeypatch):
    monkeypatch.setattr(host_service, "claim_payload", _raises(_refused()))
    reported = []
    drain = host_service.TurnPool.reap

    def reap(pool: Any) -> Any:
        # The heartbeats go on beside the last turns.
        reported.append((runner_stop.STOPPING.is_set(), host.report()["host_loops"]))
        return drain(pool)

    monkeypatch.setattr(host_service.TurnPool, "reap", reap)
    host.serve()
    host_loops = [loops for stopping, loops in reported if not stopping]
    assert host_loops
    assert all(loops == {"claims": None} for loops in host_loops)
    assert host.report()["host_loops"] == {"claims": 0}


def test_the_heartbeat_carries_the_loops_of_both_processes(host, monkeypatch):
    monkeypatch.setattr(
        SettingsSandboxManager,
        "observe",
        lambda _self: HostObservation([], {"idle_sweep": 7, "lost_turns": None}),
        raising=False,
    )
    monkeypatch.setattr(
        SettingsSandboxManager, "confirm_incidents", lambda _self, _confirmed: None, raising=False
    )
    reported = []
    claim = _queue([_job(1)], stop_after=1)

    def and_beat(**kwargs: Any) -> Any:
        reported.append(host.report()["host_loops"])
        return claim(**kwargs)

    monkeypatch.setattr(host_service, "claim_payload", and_beat)
    host.serve()
    assert reported == [{"claims": None, "idle_sweep": 7, "lost_turns": None}]


def test_a_claim_says_that_the_host_writes_the_logs_of_its_turns() -> None:
    """A control plane that cannot take them refuses the claim instead of giving a turn."""
    asked: list[bytes] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.content)
        return httpx.Response(200, content=b"null")

    with httpx.Client(transport=httpx.MockTransport(answer)) as client:
        claimed = claim_payload(
            base_url="http://control",
            host_credential="credential",
            worker_id="w1",
            lease_ttl=120,
            attestation={},
            client=client,
        )

    assert claimed is None
    (body,) = asked
    assert WorkerClaimRequest.model_validate_json(body).writes_records is True
