"""A loop of the sandbox manager gives the lines of each sandbox's work that sandbox's id."""

from __future__ import annotations

import threading
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.support.log_ids import ids_now
from tests.support.supervisor_stand_ins import StandInManager
from tests.unit.test_pre_task_subscription_sign_in import _FakeRunner
from tests.unit.test_shared_session_supervisor_archive_worker import _groups, _idle_groups

from cloud_agent_host.ephemeral_sign_in import EphemeralSignInManager
from cloud_agent_host.manager_api.terminal_manager import _TerminalManager
from cloud_agent_host.supervisor import group_lifecycle_controller
from cloud_agent_host.supervisor.member_sessions import LOST_TURN_GRACE_S
from cloud_agent_shared.errors import SandboxError
from cloud_agent_shared.log_context import LogIds

_EACH = [{"sandbox_id": "asbx_g0"}, {"sandbox_id": "asbx_g1"}]


class _Work:
    """The work on one sandbox, with the ids a line logged by it gets. The first one fails."""

    def __init__(self, error: Exception | None = None) -> None:
        self.ids: list[dict[str, Any]] = []
        self._error = error

    def __call__(self, *_args: object, **_kwargs: object) -> None:
        self.ids.append(ids_now())
        if self._error is not None and len(self.ids) == 1:
            raise self._error


@pytest.fixture
def work() -> _Work:
    return _Work(SandboxError("the first sandbox does not answer"))


@pytest.fixture
def host() -> Any:
    """A supervisor of two sandboxes that run, idle for longer than they may."""
    now = [100.0]
    manager = StandInManager()
    supervisor = hooked_supervisor(manager, idle_timeout_s=30, clock=lambda: now[0])
    _idle_groups(manager, supervisor, _groups(2))
    now[0] = 1000.0 + LOST_TURN_GRACE_S
    return SimpleNamespace(
        manager=manager, supervisor=supervisor, groups=list(supervisor._state.groups.values())
    )


def test_the_idle_sweep(host, monkeypatch, work):
    monkeypatch.setattr(host.supervisor, "stop_if_idle", work)
    host.supervisor.sweep()
    assert work.ids == _EACH
    assert ids_now() == {}


def test_a_stop_for_memory(host, monkeypatch, work):
    relief = host.supervisor._memory
    monkeypatch.setattr(relief._lifecycle, "stop_if_idle", work)
    relief._stop_longest_idle(SimpleNamespace(name="host", available_mib=1), None)
    assert work.ids == _EACH
    assert ids_now() == {}


@pytest.mark.parametrize("fault", ["", "stop", "archive"])
def test_the_network_guard(host, monkeypatch, fault):
    """It stops the sandboxes it can by their record, any other by its container, then archives."""
    host.manager.host_rule_failures = 2
    retained = replace(_groups(3)[2], sandbox_id="asbx_unknown")
    host.manager.items[retained.container_name] = replace(
        host.manager._inspection(retained, running=True), container_id="container-unknown"
    )
    done: list[tuple[str, dict[str, Any]]] = []

    def stop(_thread_id: str, *, defer_archive: bool = False, **_kwargs: object) -> None:
        step = "stop" if defer_archive else "archive"
        done.append((step, ids_now()))
        if step == fault:
            raise SandboxError(fault)

    monkeypatch.setattr(host.supervisor._lifecycle, "stop_if_idle", stop)
    monkeypatch.setattr(
        group_lifecycle_controller,
        "exact_stop_unguarded",
        lambda *_args, **_kwargs: done.append(("exact", ids_now())),
    )
    host.supervisor.guard_network()
    one, other = _EACH
    assert done == [
        ("exact", {"sandbox_id": "asbx_unknown"}),
        *(
            [("stop", one), ("exact", one), ("stop", other), ("exact", other)]
            if fault == "stop"
            else [("stop", one), ("stop", other), ("archive", one), ("archive", other)]
        ),
    ]
    assert ids_now() == {}


@pytest.mark.parametrize("error", [SandboxError("it ended meanwhile"), ValueError("a fault")])
def test_the_close_of_lost_turns(host, monkeypatch, error):
    work = _Work(error)
    for group in host.groups:
        [member] = group.members.values()
        member.current_turn, member.lease_token = object(), "lease"
        member.lost_turn = SimpleNamespace(
            turn=member.current_turn, residency=("lease", 1), lost_at=0.0
        )
    monkeypatch.setattr(host.supervisor._sessions, "abandon", work)
    host.supervisor.close_lost_turns()
    assert work.ids == _EACH
    assert ids_now() == {}


def test_the_checkpoints_of_the_measurements(host, work):
    """They are built on threads of their own, which start without ids."""
    for group in host.groups:
        [member] = group.members.values()
        member.lease_token = "lease"
        member.window = SimpleNamespace(
            handle=SimpleNamespace(measurement_id="measured"),
            checkpoint_running=False,
            checkpoint_seq=lambda: 1,
            duration_ms=lambda: 1,
            collecting_snapshot=work,
        )
    windows = host.supervisor._windows
    windows._report_due_checkpoints()
    windows.quiesce()
    assert sorted(work.ids, key=str) == _EACH


def test_the_run_recorder(host, monkeypatch):
    work = _Work()
    monkeypatch.setattr(host.supervisor._runs, "_archive", SimpleNamespace(record_run=work))
    host.supervisor._runs.record_changed()
    assert work.ids == _EACH
    assert ids_now() == {}


def test_the_checkpoint_retry(host, monkeypatch, work):
    not_begun = _Work()
    for group in host.groups:
        group.inspection = replace(group.inspection, running=False)
    checkpoints = host.supervisor._checkpoints
    archive = SimpleNamespace(
        checkpoints_due=lambda: ["asbx_g0", "asbx_g1"],
        retry_checkpoint=work,
        checkpoint_not_begun=not_begun,
    )
    monkeypatch.setattr(checkpoints, "_archive", archive)
    monkeypatch.setattr(checkpoints, "_busy", lambda: False)
    checkpoints.run_due()
    assert work.ids == _EACH
    assert not_begun.ids == _EACH[:1]
    assert ids_now() == {}


def test_the_terminal_reaper(work):
    """A terminal knows its chat as well."""
    released = _Work()

    def terminal(number: int) -> Any:
        return SimpleNamespace(
            log_ids=LogIds(thread_id=f"athr_{number}", sandbox_id=f"asbx_g{number}"),
            expired=lambda **_kwargs: True,
            close=work,
            release_activity=released,
        )

    terminals = _TerminalManager(idle_ttl_s=30, hard_ttl_s=60, max_sessions=8)
    terminals._sessions = {f"athr_{number}": {"term_1": terminal(number)} for number in (0, 1)}
    terminals.reap()
    chats = [{"thread_id": f"athr_{number}", **ids} for number, ids in enumerate(_EACH)]
    assert work.ids == chats
    assert released.ids == chats[:1]
    assert ids_now() == {}


def test_the_sign_in_reaper(work):
    sign_ins = EphemeralSignInManager(runner=_FakeRunner(), ttl_s=0)

    def entry(session_id: str) -> Any:
        return SimpleNamespace(
            session_id=session_id,
            runtime_id="codex",
            created_at=0.0,
            cleanup_lock=threading.Lock(),
            terminal=SimpleNamespace(close=lambda **_kwargs: None),
            prepared=SimpleNamespace(cleanup=work),
        )

    sign_ins._sessions = {name: entry(name) for name in ("sgn_a", "sgn_b")}
    sign_ins.reap()
    assert work.ids == [{"sandbox_id": "asgn_sgn_a"}, {"sandbox_id": "asgn_sgn_b"}]
    assert ids_now() == {}
