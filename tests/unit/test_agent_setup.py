"""Environment scripts run in a retained container."""

from __future__ import annotations

import threading

import pytest

from cloud_agent_host.container.sandbox import SandboxProcess
from cloud_agent_host.environment.setup import run_setup


class _Process(SandboxProcess):
    def __init__(self, *, lines: list[str], exit_code: int = 0, silent: bool = False) -> None:
        self._lines = lines
        self._exit_code = exit_code
        self._silent = silent
        self._killed = threading.Event()
        self.killed = False
        self.waited = False

    def lines(self):
        if self._silent:
            self._killed.wait()
            return
        yield from self._lines

    def poll(self) -> int | None:
        return None if self._silent and not self.killed else self._exit_code

    def stderr_text(self) -> str:
        return ""

    def kill(self) -> None:
        self.killed = True
        self._killed.set()

    def wait(self) -> int:
        self.waited = True
        return self._exit_code


class _Backend:
    def __init__(self, process: _Process) -> None:
        self.process = process
        self.scripts = []

    def spawn_environment_script(self, *, phase, script, env):
        self.scripts.append((phase, script, env))
        return self.process


def test_a_script_runs_as_its_phase():
    backend = _Backend(_Process(lines=["installing\n"]))

    result = run_setup(script="pip install -e .", backend=backend, phase="setup")

    assert result.ran is True
    assert result.exit_code == 0
    assert backend.scripts == [("setup", "pip install -e .", {})]


def test_failed_setup_returns_a_bounded_diagnostic_tail():
    backend = _Backend(_Process(lines=["x" * 600], exit_code=7))

    result = run_setup(script="exit 7", backend=backend, phase="setup")

    assert result.exit_code == 7
    assert len(result.detail) == 500


def test_silent_setup_is_killed_and_reaped_at_its_resource_deadline():
    process = _Process(lines=[], silent=True)
    backend = _Backend(process)

    result = run_setup(
        script="sleep forever",
        backend=backend,
        phase="setup",
        timeout_s=0.01,
    )

    assert result.exit_code == 124
    assert process.waited is True
    assert process.killed is True


def test_a_cancelled_setup_says_it_was_stopped_rather_than_out_of_time():
    """Environment preparation is revoked through ``cancel``; it is a Stop, not a timeout."""
    process = _Process(lines=[], silent=True)
    backend = _Backend(process)
    cancel = threading.Event()
    cancel.set()

    result = run_setup(
        script="npm ci",
        backend=backend,
        phase="setup",
        timeout_s=900,
        cancel=cancel,
    )

    assert (result.ran, result.exit_code, result.detail) == (True, 130, "setup was stopped")
    assert process.killed is True
    assert process.waited is True


@pytest.mark.parametrize("script", ["", " \n"])
def test_blank_script_does_not_spawn_a_process(script: str):
    backend = _Backend(_Process(lines=[]))

    result = run_setup(script=script, backend=backend, phase="setup")

    assert result.ran is False
    assert backend.scripts == []
