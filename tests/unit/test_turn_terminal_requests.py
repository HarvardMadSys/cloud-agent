"""What a turn asks for around its workspace's preparation, and what it does when that fails.

``test_turn_suspensions`` says what the sandbox manager makes of the requests.
"""

from __future__ import annotations

from typing import Any

import pytest
from tests.unit.test_agent_runner import (  # noqa: F401 - the autouse pytest fixture
    _reset_profiling_cache,
    _run_shared_boundary_case,
)

from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_shared.contract.manager_members import (
    RESUME_UNDER_LEASE,
    SUSPEND_UNDER_LEASE,
    SharedSuspensionRequest,
)

_STEPS = {SUSPEND_UNDER_LEASE: "manager suspends", RESUME_UNDER_LEASE: "manager resumes"}


def _run(monkeypatch: pytest.MonkeyPatch, *, away: bool = False) -> tuple[int, list[Any]]:
    """Run a turn; its exit code and its requests about the terminals, in their order."""
    asked: list[Any] = []

    def configure(control: Any, supervisor: Any, _finish: Any) -> None:
        def send_step(call: Any, _thread_id: str, request: Any, **_options: Any) -> dict[str, Any]:
            if call not in _STEPS:
                return {"native_session_id": "native-existing"}
            assert request == SharedSuspensionRequest(token="lease", job_id="ajob_1")
            asked.append(_STEPS[call])
            if away:
                raise SandboxManagerError(503, "the sandbox manager is away")
            return {"ok": True}

        control.suspend_terminals.side_effect = asked.append
        control.resume_terminals.side_effect = lambda: asked.append("control plane resumes")
        supervisor.send_step.side_effect = send_step

    result, *_ = _run_shared_boundary_case(monkeypatch, 0, None, "claude-code", configure=configure)
    return result, asked


@pytest.mark.parametrize("away", [False, True])
def test_a_turn_asks_the_control_plane_and_its_sandbox_manager(monkeypatch, away: bool):
    """The control plane's part is as it was; what the sandbox manager says ends no turn."""
    assert _run(monkeypatch, away=away) == (
        0,
        ["workspace_preparing", "manager suspends", "manager resumes", "control plane resumes"],
    )
