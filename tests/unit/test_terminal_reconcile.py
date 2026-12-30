"""Replaying settled-terminal recovery markers after a restart."""

from __future__ import annotations

import asyncio
import contextlib
import io
import logging
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from tests.support.host_calls import Asked, HostOf
from tests.support.storage import OneFake

from cloud_agent.sandbox_manager.sandbox_manager_client import (
    SandboxManagerClient,
    SandboxManagerError,
)
from cloud_agent.workers import terminal_replay
from cloud_agent.workers.attempts import reap_expired_attempts
from cloud_agent.workers.terminal_replay import ReplayCursor, _reconcile_settled_terminals
from cloud_agent_shared.contract.manager_terminals import (
    RESUME_TERMINALS,
    TerminalCoordinationRequest,
)
from cloud_agent_shared.logging_utils import TextLogFormatter

pytestmark = pytest.mark.asyncio


@pytest.fixture
def store() -> OneFake:
    return OneFake(
        SimpleNamespace(
            mark_terminal_resume_complete=AsyncMock(return_value=True),
            terminal_resume_page=AsyncMock(
                return_value=[
                    {
                        "id": "ajob_test",
                        "updated_at": 1,
                        "thread_id": "athr_test",
                        "thread_sandbox": {
                            "thread_id": "athr_test",
                            "origin_thread_id": "athr_test",
                        },
                    }
                ]
            ),
        )
    )


_RESUMED = {"ok": True, "resumed": 1}


class _Host(HostOf):
    """A sandbox manager that takes the chat's registration and resumes its terminals."""

    def __init__(self) -> None:
        self.register_shared_sandbox = AsyncMock(return_value={"ok": True})
        self.resume = AsyncMock(return_value=_RESUMED)
        super().__init__({RESUME_TERMINALS: self.resume})


def _asked(workspace_id: str, job_id: str) -> Asked:
    return Asked(workspace_id, TerminalCoordinationRequest(job_id=job_id))


async def test_a_settled_terminal_resume_retries_until_the_sandbox_manager_confirms(
    monkeypatch, store: SimpleNamespace
) -> None:
    """A refused resume leaves the marker set; the next pass clears it."""
    sandbox_manager = _Host()
    sandbox_manager.resume.side_effect = [
        SandboxManagerError(503, "sandbox manager unavailable"),
        _RESUMED,
    ]
    monkeypatch.setattr(
        "cloud_agent.sandbox_manager.sandbox_manager_routing.sandbox_manager_for_host",
        Mock(return_value=sandbox_manager),
    )

    await _reconcile_settled_terminals(store, cursor=ReplayCursor())
    store.mark_terminal_resume_complete.assert_not_awaited()

    await _reconcile_settled_terminals(store, cursor=ReplayCursor())
    store.mark_terminal_resume_complete.assert_awaited_once_with(job_id="ajob_test")
    assert sandbox_manager.resume.await_count == 2
    sandbox_manager.resume.assert_awaited_with(_asked("athr_test", "ajob_test"))


@pytest.mark.parametrize("step", ["register_shared_sandbox", "resume"])
@pytest.mark.parametrize(("status", "ended"), [(404, True), (410, True), (503, False)])
async def test_a_workspace_its_manager_no_longer_holds_has_nothing_to_resume(
    monkeypatch, store: SimpleNamespace, step: str, status: int, ended: bool
) -> None:
    """An update of the host archives its groups, and their terminals end with it."""
    failed = SandboxManagerError(status, "shared chat workspace is not materialized")
    manager = _Host()
    getattr(manager, step).side_effect = failed
    monkeypatch.setattr(
        "cloud_agent.sandbox_manager.sandbox_manager_routing.sandbox_manager_for_host",
        Mock(return_value=manager),
    )

    await _reconcile_settled_terminals(store, cursor=ReplayCursor())

    assert store.mark_terminal_resume_complete.await_count == ended


async def test_a_pass_over_an_unreachable_host_logs_one_line_for_each_chat(
    monkeypatch, store: SimpleNamespace
) -> None:
    """Every pass meets the same host again, so a traceback each time would fill the log."""

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("All connection attempts failed", request=request)

    (row,) = store.terminal_resume_page.return_value
    row["thread_sandbox"].update(
        sandbox_id="asbx_test",
        generation=1,
        runtime_id="codex",
        resident_slot_capacity=8,
        memory_limit="6g",
        cpu_limit="3",
        disk_limit_mib=16384,
        stop_timeout_seconds=20,
        group_members=[{"thread_id": "athr_test", "resident_slot_id": 0}],
    )
    written = io.StringIO()
    handler = logging.StreamHandler(written)
    handler.setFormatter(TextLogFormatter())
    monkeypatch.setattr(terminal_replay.logger, "handlers", [handler])
    async with httpx.AsyncClient(transport=httpx.MockTransport(refuse)) as client:
        monkeypatch.setattr(
            "cloud_agent.sandbox_manager.sandbox_manager_routing.sandbox_manager_for_host",
            Mock(return_value=SandboxManagerClient("http://host-a:8092", "token", client=client)),
        )
        await _reconcile_settled_terminals(store, cursor=ReplayCursor())

    (line,) = written.getvalue().splitlines()
    assert "job_id=ajob_test" in line
    assert line.endswith('exc="host-a:8092 ConnectError: All connection attempts failed"')
    store.mark_terminal_resume_complete.assert_not_awaited()


async def test_a_missing_owner_sandbox_manager_keeps_the_marker_for_retry(
    monkeypatch, store: SimpleNamespace
) -> None:
    """A routing/configuration fault must not be reported as recovered."""
    monkeypatch.setattr(
        "cloud_agent.sandbox_manager.sandbox_manager_routing.sandbox_manager_for_host",
        Mock(return_value=None),
    )

    await _reconcile_settled_terminals(store, cursor=ReplayCursor())

    store.mark_terminal_resume_complete.assert_not_awaited()


async def test_a_cancelled_pre_claim_job_has_no_workspace_to_resume(
    monkeypatch, store: SimpleNamespace
) -> None:
    """A queued cancellation can retire its marker without contacting Docker."""
    store.terminal_resume_page.return_value = [
        {
            "id": "ajob_test",
            "updated_at": 1,
            "thread_id": "athr_test",
            "thread_sandbox": None,
        }
    ]
    sandbox_manager = Mock()
    monkeypatch.setattr(
        "cloud_agent.sandbox_manager.sandbox_manager_routing.sandbox_manager_for_host",
        sandbox_manager,
    )

    await _reconcile_settled_terminals(store, cursor=ReplayCursor())

    sandbox_manager.assert_not_called()
    store.mark_terminal_resume_complete.assert_awaited_once_with(job_id="ajob_test")


async def test_one_broken_host_does_not_skip_other_terminal_markers(
    monkeypatch, store: SimpleNamespace
) -> None:
    """Recovery is isolated per job because a pool can lose only one sandbox manager."""
    store.terminal_resume_page.return_value = [
        {
            "id": "ajob_broken",
            "updated_at": 1,
            "thread_id": "athr_broken",
            "thread_sandbox": {"thread_id": "athr_broken"},
        },
        {
            "id": "ajob_ready",
            "updated_at": 2,
            "thread_id": "athr_ready",
            "thread_sandbox": {"thread_id": "athr_ready"},
        },
    ]
    broken = SimpleNamespace(
        register_shared_sandbox=AsyncMock(
            side_effect=SandboxManagerError(503, "sandbox manager unavailable")
        )
    )
    ready = _Host()
    monkeypatch.setattr(
        "cloud_agent.sandbox_manager.sandbox_manager_routing.sandbox_manager_for_host",
        Mock(side_effect=[broken, ready]),
    )

    await _reconcile_settled_terminals(store, cursor=ReplayCursor())

    store.mark_terminal_resume_complete.assert_awaited_once_with(job_id="ajob_ready")
    ready.resume.assert_awaited_once_with(_asked("athr_ready", "ajob_ready"))


async def test_a_sandbox_manager_that_never_answers_does_not_hold_up_the_reaper(
    monkeypatch, store: SimpleNamespace
) -> None:
    """Replay runs beside the reaper's pass, so a silent host delays only its markers."""
    replay_started = asyncio.Event()
    replay_cancelled = asyncio.Event()

    async def silent_sandbox_manager(_store: Any, _job_id: str | None) -> Any:
        replay_started.set()
        try:
            await asyncio.Event().wait()
        finally:
            replay_cancelled.set()

    monkeypatch.setattr(
        "cloud_agent.sandbox_manager.sandbox_manager_routing.hydrate_shared_sandbox_manager",
        silent_sandbox_manager,
    )
    store.reap_expired = AsyncMock(return_value=[])
    task = asyncio.create_task(
        reap_expired_attempts(store, interval_seconds=0.001)  # type: ignore[arg-type]
    )
    try:
        async with asyncio.timeout(10):
            await replay_started.wait()
            while store.reap_expired.await_count < 2:
                await asyncio.sleep(0.005)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    assert store.reap_expired.await_count >= 2
    store.mark_terminal_resume_complete.assert_not_awaited()
    assert replay_cancelled.is_set(), "stopping the reaper must stop the replay with it"
