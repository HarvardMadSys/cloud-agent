"""The ids on the lines of the host service and of a turn's own process."""

# ruff: noqa: F811 -- the imported fixture is a parameter
from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.log_ids import ids_now
from tests.support.process_backend import ProcessBackend
from tests.support.served_logs import ids_in, process_logs
from tests.unit.test_agent_runner import _JOB, _run_shared_boundary_case
from tests.unit.test_runner_host_handover import _serve_child, _verified_rules
from tests.unit.test_runner_host_service import (
    FakeHandle,
    _delivered_job,
    _queue,
    _serve,
    service,  # noqa: F401 -- the fixture
)

from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.logging_utils import configure_process_logging
from cloud_agent_host.network.network_guard import VERIFICATION_KEY
from cloud_agent_host.service import host_service
from cloud_agent_host.service.host_runtime import (
    LAUNCH_NOT_STARTED,
    LAUNCH_STARTED,
    LaunchResult,
)
from cloud_agent_host.turn import turn_child
from cloud_agent_shared import log_context

if TYPE_CHECKING:
    import io


def _lines(written: io.StringIO) -> list[dict[str, Any]]:
    return [json.loads(line) for line in written.getvalue().splitlines() if line.startswith("{")]


def test_the_host_service_names_each_turn_it_hands_over_and_each_that_ends(
    service, monkeypatch
) -> None:
    monkeypatch.setenv("AGENT_LOG_FORMAT", "json")
    _identity, backend, _released = service
    jobs = [
        {**_delivered_job(), "job_id": f"ajob_{n}", "attempt_id": n, "thread_id": f"athr_{n}"}
        for n in (1, 2)
    ]
    named = [{name: job[name] for name in ("job_id", "attempt_id", "thread_id")} for job in jobs]
    monkeypatch.setattr(host_service, "claim_payload", _queue(jobs))
    held: list[dict[str, Any]] = []

    def launch(job: dict[str, Any]) -> LaunchResult:
        held.append(ids_now())
        if job["job_id"] == "ajob_1":
            handle = FakeHandle()
            handle.exit_code = 0
            return LaunchResult(LAUNCH_STARTED, handle)
        return LaunchResult(LAUNCH_NOT_STARTED, None, "no process")

    with process_logs(monkeypatch) as written:
        configure_process_logging()
        assert _serve(backend, launch=launch) == 0
    assert held == named
    lines = {line["message"]: ids_in(line) for line in _lines(written)}
    assert lines["agent_turn_finished"] == named[0]
    assert lines["agent_turn_launch_failed"] == named[1]
    # Between two turns the service works on none.
    assert ids_now() == {}


def test_a_turns_process_names_the_turn_from_its_first_step(monkeypatch) -> None:
    """The backend's checks come before the turn is accepted, and can log."""
    backend = ProcessBackend(acknowledged_unsafe=True)
    seen: list[dict[str, Any]] = []

    def preflight(**_kwargs: Any) -> None:
        seen.append(ids_now())
        raise SandboxError("not ready")

    monkeypatch.setattr(backend, "check_ready", preflight)
    payload = {**_delivered_job(), "attempt_id": 7, VERIFICATION_KEY: _verified_rules()}
    code, answer = _serve_child(monkeypatch, backend, payload)
    assert (code, answer.split()[0]) == (2, "declined")
    assert seen == [{"job_id": payload["job_id"], "attempt_id": 7, "thread_id": "athr_1"}]


def test_a_spare_that_got_no_turn_names_none(monkeypatch) -> None:
    monkeypatch.setattr(turn_child, "read_turn_input", lambda *, spare: None)
    read_fd, write_fd = os.pipe()
    try:
        code = turn_child._serve_turn(
            handover_fd=write_fd, base_url="http://control", worker_id="w", host="h", spare=True
        )
    finally:
        os.close(read_fd)
        os.close(write_fd)
    assert (code, log_context._process) == (0, {})


@pytest.mark.parametrize("log_format", ["json", "text"])
def test_one_line_names_the_attempt_and_where_it_runs(monkeypatch, log_format: str) -> None:
    monkeypatch.setenv("AGENT_LOG_FORMAT", log_format)
    sandboxes: list[object] = []

    def configure(control: Any, supervisor: Any, _finish: Any) -> None:
        reserve = control.reserve_chat_sandbox.side_effect
        control.reserve_chat_sandbox.side_effect = lambda seed: {
            **reserve(seed),
            "sandbox_id": "asbx_reserved",
        }
        acquire = supervisor.acquire_shared.side_effect

        def acquired(*args: Any, **kwargs: Any) -> Any:
            sandboxes.append(ids_now().get("sandbox_id"))
            return acquire(*args, **kwargs)

        supervisor.acquire_shared.side_effect = acquired

    with process_logs(monkeypatch) as written:
        configure_process_logging()
        _run_shared_boundary_case(monkeypatch, 0, None, "claude-code", configure=configure)
    [line] = [line for line in written.getvalue().splitlines() if "agent_attempt_placed" in line]
    named = {
        "job_id": _JOB.job_id,
        "attempt_id": _JOB.attempt_id,
        "thread_id": _JOB.thread_id,
        "sandbox_id": "asbx_reserved",
        "host": "host-a",
    }
    if log_format == "json":
        assert {name: json.loads(line).get(name) for name in named} == named
    else:
        assert line.endswith(" ".join(f"{name}={value}" for name, value in named.items()))
    # The process names its sandbox before it asks the sandbox manager for it.
    assert sandboxes == ["asbx_reserved"]
