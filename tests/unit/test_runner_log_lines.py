"""What the runner reports is a log line, with an event and the ids it speaks of as fields."""

# ruff: noqa: F811 -- imported pytest fixtures remain parameters
from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

import httpx
import pytest
from tests.unit.test_host_beat_sandboxes import beat_client  # noqa: F401 - the pytest fixture
from tests.unit.test_runner_host_service import (
    FakeHandle,
    FakeHeartbeat,
    service,  # noqa: F401 - the pytest fixture
)
from tests.unit.test_runner_host_settings import _JOB

from cloud_agent_host import claimed_job
from cloud_agent_host.container.sandbox import ProcessBackend
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.service import host_service, runner_stop
from cloud_agent_host.service.host_runtime import LAUNCH_STARTED, LaunchResult
from cloud_agent_host.turn import turn_child

if TYPE_CHECKING:
    from collections.abc import Callable


@pytest.fixture(autouse=True)
def _info(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="cloud_agent_host.runner")


@pytest.fixture(autouse=True)
def _prints_nothing(capfd: pytest.CaptureFixture[str]) -> Any:
    yield
    assert capfd.readouterr() == ("", "")


def _said(caplog: pytest.LogCaptureFixture, event: str, *fields: str) -> tuple[Any, ...]:
    """The one record of ``event``: its message, then ``fields`` of it."""
    [record] = [found for found in caplog.records if getattr(found, "event", None) == event]
    return (record.getMessage(), *(getattr(record, field) for field in fields))


def _serve(backend: Any, claim: Callable[..., Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(host_service, "claim_payload", claim)
    served = host_service.run_forever(
        base_url="http://control",
        worker_id="runner-a",
        backend=backend,
        host="host-a",
        spawn_turn=lambda _payload: LaunchResult(LAUNCH_STARTED, FakeHandle()),
    )
    assert served == 0


def test_the_service_logs_what_each_claim_came_to(service, monkeypatch, caplog):
    _identity, backend, _released = service
    request = httpx.Request("POST", "http://control/claim")
    refusal = httpx.Response(503, json={"detail": "not now"}, request=request)
    answers: list[Exception | None] = [
        claimed_job.ClaimUnreachable("connection refused"),
        KeyError("lease"),
        httpx.HTTPStatusError("refused", request=request, response=refusal),
        None,
    ]

    def claim(**_kwargs: Any) -> None:
        if (answer := answers.pop(0)) is not None:
            raise answer
        runner_stop.STOPPING.set()

    _serve(backend, claim, monkeypatch)

    serving = ("worker_id", "host", "sandbox_backend", "turns_at_once")
    assert _said(caplog, "agent_runner_serving", *serving)[1:] == (
        "runner-a",
        "host-a",
        backend.name,
        3,
    )
    assert _said(caplog, "agent_claim_unreachable", "worker_id") == (
        "control plane unreachable, retrying: connection refused",
        "runner-a-1",
    )
    assert _said(caplog, "agent_claim_failed", "worker_id", "error_type") == (
        "claim failed unexpectedly: 'lease'",
        "runner-a-2",
        "KeyError",
    )
    assert _said(caplog, "agent_claim_refused", "worker_id", "status_code") == (
        "claim refused: 503 Service Unavailable not now; retrying with backoff",
        "runner-a-3",
        503,
    )
    assert _said(caplog, "agent_claims_accepted_again") == (
        "claims accepted again after 1 refused",
    )
    assert _said(caplog, "agent_runner_stopping", "running")[1:] == (0,)


def test_a_host_whose_credential_was_rejected_logs_that_it_claims_no_more(
    service, monkeypatch, caplog
):
    _identity, backend, _released = service

    def claim(**_kwargs: Any) -> None:
        assert FakeHeartbeat.last is not None
        FakeHeartbeat.last.removed.set()

    monkeypatch.setattr(host_service, "_stay_down", lambda: None)
    _serve(backend, claim, monkeypatch)

    assert _said(caplog, "agent_claims_ended", "host") == (
        "this host's credential was rejected; not claiming further work",
        "host-a",
    )


def _away(*_args: Any, **_kwargs: Any) -> Any:
    raise SandboxManagerError(503, "the sandbox manager is away")


def test_a_stop_that_was_not_applied_names_its_chat(monkeypatch, caplog):
    manager = SimpleNamespace(stop_shared_idle=_away, close=Mock())
    monkeypatch.setattr(host_service, "sandbox_manager_from_env", lambda: manager)

    host_service._stop_retained_sandboxes(
        [{"thread_id": "athr_1", "generation": 4, "activation_generation": 2}]
    )

    said = _said(
        caplog,
        "agent_idle_stop_not_applied",
        "thread_id",
        "generation",
        "activation_generation",
        "error_type",
    )
    assert "the sandbox manager is away" in said[0]
    assert said[1:] == ("athr_1", 4, 2, "SandboxManagerError")


def test_a_sandbox_manager_that_is_away_is_logged(monkeypatch, caplog, beat_client):
    monkeypatch.setattr(host_service, "sandbox_manager_from_env", _away)

    host_service._stop_retained_sandboxes([{"thread_id": "athr_1"}])
    assert host_service._retained_sandbox_heartbeat_rows(beat_client) is None
    host_service._handle_host_residencies_lost(
        [{"thread_id": "athr_1", "generation": 1}], beat_client
    )

    for event in (
        "agent_idle_stops_failed",
        "agent_sandbox_observation_failed",
        "agent_residency_cleanup_failed",
    ):
        message, error_type = _said(caplog, event, "error_type")
        assert "the sandbox manager is away" in message
        assert error_type == "SandboxManagerError"


def test_a_claimed_attempt_is_logged_once_with_its_ids(monkeypatch, caplog):
    monkeypatch.setattr(turn_child, "Heartbeater", Mock())
    monkeypatch.setattr(turn_child, "ControlPlane", Mock())
    monkeypatch.setattr(turn_child, "_run_shared_live_attempt", Mock(return_value=0))

    turn_child.run_turn(
        _JOB,
        base_url="http://control",
        worker_id="runner-a-1",
        backend=ProcessBackend(acknowledged_unsafe=True),
        host="host-a",
    )

    fields = ("job_id", "attempt_id", "attempt_no", "runtime", "worker_id", "host")
    assert _said(caplog, "agent_attempt_claimed", *fields) == (
        "agent_attempt_claimed",
        _JOB.job_id,
        _JOB.attempt_id,
        _JOB.attempt_no,
        _JOB.runtime,
        "runner-a-1",
        "host-a",
    )
