"""Lifespan startup and shutdown release the pool even when a step fails."""

from __future__ import annotations

import asyncio
import gc
import weakref
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock

import asyncpg
import httpx
import pytest
from fastapi import FastAPI
from tests.support.background_loops import end_loops, loop_names, loop_task, start_loop

from cloud_agent.app import lifespan
from cloud_agent.bootstrap import lifespan as lifespan_module
from cloud_agent.bootstrap.background_loops import BackgroundLoops
from cloud_agent.mcp import refresh as mcp_refresh
from cloud_agent.measurement.measurement_writer import MeasurementWriter, reset_writer
from cloud_agent.settings import number_setting, reset_settings
from cloud_agent.source_control import (
    github_user_token,
    source_control as gitlab_oauth,
    source_control_runtime,
)
from cloud_agent.source_control.source_control_runtime import SourceControlRuntime

_EXPECTED_SHUTDOWN_TASKS = (
    "settings_task",
    "mcp_maintenance_task",
    "mcp_catalog_task",
    "reaper_task",
    "residency_ends_task",
    "environment_maintenance_task",
    "notification_maintenance_task",
    "queued_follow_up_maintenance_task",
    "goal_wakeup_maintenance_task",
    "goal_scheduling_maintenance_task",
    "pending_message_maintenance_task",
    "sandbox_deletion_task",
    "sandbox_move_out_task",
    "capacity_task",
    "attempt_summaries_task",
    "agent_memory_task",
    "queue_monitor_task",
    "profiling_policy_task",
    "compute_resource_task",
    "account_access_task",
    "account_broadcast_task",
    "running_turn_exceptions_task",
    "notification_listener_task",
)

_BEFORE_SOURCE = frozenset(
    {
        "storage",
        "initialize_settings",
        "bind_identity_source",
        "synchronize_settings",
        "async_client",
        "source_control",
    }
)

#: No loop starts before everything that the loops use is built.
_BEFORE_LOOPS = _BEFORE_SOURCE | {"owner_change_signal"}

_QUIET_ENV = (
    "AGENT_GITHUB_APP_ID",
    "AGENT_GITHUB_APP_PRIVATE_KEY",
    "AGENT_GITHUB_APP_PRIVATE_KEY_PATH",
    "AGENT_GITHUB_APP_CLIENT_ID",
    "AGENT_GITHUB_APP_CLIENT_SECRET",
    "AGENT_GITHUB_API",
    "AGENT_GITLAB_OAUTH_CLIENT_ID",
    "AGENT_GITLAB_OAUTH_CLIENT_SECRET",
    "AGENT_GITLAB_OAUTH_REDIRECT_URI",
    "AGENT_SOURCE_CONTROL_ENCRYPTION_KEY",
)


class Boom(RuntimeError):
    """Failure injected at one startup or shutdown step."""


@dataclass(frozen=True)
class _Stage:
    name: str
    background: bool
    opens_http: bool
    stops: bool


def _shared(*rows: tuple[str, bool, bool]) -> list[_Stage]:
    return [
        _Stage(name, background, opens_http, stops)
        for name, opens_http, stops in rows
        for background in (False, True)
    ]


def _only(background: bool, *rows: tuple[str, bool, bool]) -> list[_Stage]:
    return [_Stage(name, background, opens_http, stops) for name, opens_http, stops in rows]


_STAGES = [
    *_shared(
        ("measurement_writer", True, True),
        ("reset_writer", True, True),
        ("body", True, True),
    ),
    *_only(
        True,
        # The first two fail before startup reads the background flag, so one
        # mode stands for both.
        ("storage", False, False),
        ("async_client", False, False),
        ("source_control", True, False),
        ("compute_run", True, False),
        ("mcp_catalog_run", True, False),
        ("owner_change_signal", True, False),
        ("listen", True, False),
    ),
]


@dataclass
class _Prepared:
    app: FastAPI
    pool: _Pool
    clients: list[_Client]
    events: list[str]
    resets: list[int]
    writer_resets: list[int]


class _Pool:
    def __init__(self, events: list[str], error: str | None) -> None:
        self._events = events
        self._error = error
        self.closes = 0

    async def close(self) -> None:
        self.closes += 1
        self._events.append("pool")
        if self._error:
            raise RuntimeError(self._error)


class _Client:
    def __init__(self, events: list[str]) -> None:
        self._events = events
        self.closed = 0

    async def aclose(self) -> None:
        self.closed += 1
        self._events.append("http")


class _IdleWorker:
    def __init__(self, events: list[str], label: str) -> None:
        self._events = events
        self._label = label

    async def run(self) -> None:
        try:
            await asyncio.Event().wait()
        finally:
            self._events.append(self._label)


class _RaisingWorker:
    def __init__(self, stage: str) -> None:
        self._stage = stage

    def run(self) -> None:
        raise Boom(self._stage)


def _boom(stage: str) -> Any:
    def fail(*_args: object, **_kwargs: object) -> None:
        raise Boom(stage)

    return fail


def _idle(events: list[str], label: str) -> Any:
    async def wait(*_args: object, **_kwargs: object) -> None:
        try:
            await asyncio.Event().wait()
        finally:
            events.append(label)

    return wait


def _idle_method(events: list[str], label: str) -> Any:
    async def wait(self: object, *_args: object, **_kwargs: object) -> None:
        del self
        try:
            await asyncio.Event().wait()
        finally:
            events.append(label)

    return wait


@pytest.fixture(autouse=True)
async def _isolated_lifespan_state():
    reset_settings()
    reset_writer(None)
    before = asyncio.all_tasks()
    yield
    leftover = asyncio.all_tasks() - before - {asyncio.current_task()}
    for task in leftover:
        task.cancel()
    if leftover:
        await asyncio.gather(*leftover, return_exceptions=True)
    reset_settings()
    reset_writer(None)


def _prepare(
    monkeypatch: pytest.MonkeyPatch,
    *,
    stage: str | None = None,
    host_error: str | None = None,
    pool_error: str | None = None,
    maintenance_error: str | None = None,
    freeze_heap: bool = False,
) -> _Prepared:
    events: list[str] = []
    if not freeze_heap:
        # Its full collection of this process's heap costs each startup about
        # 0.35 s; only the test of the freeze needs it.
        monkeypatch.setattr(lifespan_module, "_startup_heap_frozen", nullcontext)
    clients: list[_Client] = []
    resets: list[int] = []
    writer_resets: list[int] = []
    pool = _Pool(events, pool_error)

    monkeypatch.setenv("AGENT_DATABASE_URL", "postgresql://test-only")
    for name in _QUIET_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(asyncpg, "create_pool", AsyncMock(return_value=pool))
    monkeypatch.setattr("cloud_agent.settings.initialize_settings", AsyncMock())
    monkeypatch.setattr(
        "cloud_agent.bootstrap.identity.bind_identity_source",
        AsyncMock(return_value=None),
    )

    real_reset = reset_settings

    def spy_reset() -> None:
        resets.append(1)
        events.append("reset_settings")
        real_reset()

    monkeypatch.setattr("cloud_agent.settings.reset_settings", spy_reset)

    real_reset_writer = reset_writer

    def spy_reset_writer(writer: MeasurementWriter | None = None) -> None:
        writer_resets.append(1)
        if stage == "reset_writer":
            raise Boom("reset_writer")
        if writer is None:
            events.append("reset_writer")
        real_reset_writer(writer)

    monkeypatch.setattr("cloud_agent.measurement.measurement_writer.reset_writer", spy_reset_writer)

    real_shutdown = MeasurementWriter.shutdown

    async def spy_shutdown(self: MeasurementWriter, *args: object, **kwargs: object) -> object:
        events.append("writer")
        return await real_shutdown(self, *args, **kwargs)

    monkeypatch.setattr(MeasurementWriter, "shutdown", spy_shutdown)

    def make_client(*_args: object, **_kwargs: object) -> _Client:
        if stage == "async_client":
            raise Boom("async_client")
        client = _Client(events)
        clients.append(client)
        return client

    monkeypatch.setattr(httpx, "AsyncClient", make_client)

    async def close_host() -> None:
        events.append("host")
        if host_error:
            raise RuntimeError(host_error)

    async def close_sandbox_managers() -> None:
        events.append("sandbox_managers")

    monkeypatch.setattr("cloud_agent.mcp.runtime.close_host", close_host)
    monkeypatch.setattr(
        "cloud_agent.sandbox_manager.sandbox_manager_routing.close_sandbox_manager_clients",
        close_sandbox_managers,
    )

    real_aclose = SourceControlRuntime.aclose

    async def spy_aclose(self: SourceControlRuntime) -> None:
        events.append("source")
        await real_aclose(self)

    monkeypatch.setattr(SourceControlRuntime, "aclose", spy_aclose)

    for target, label in (
        ("cloud_agent.settings.synchronize_settings", "settings_task"),
        ("cloud_agent.bootstrap.loops.reap_expired_attempts", "reaper_task"),
        ("cloud_agent.workers.residency_ends.run_residency_ends", "residency_ends_task"),
        (
            "cloud_agent.workers.environment_maintenance.run_environment_maintenance",
            "environment_maintenance_task",
        ),
        (
            "cloud_agent.workers.notification_maintenance.run_notification_maintenance",
            "notification_maintenance_task",
        ),
        (
            "cloud_agent.bootstrap.loops.run_queued_follow_up_maintenance",
            "queued_follow_up_maintenance_task",
        ),
        (
            "cloud_agent.bootstrap.loops.run_goal_wakeup_maintenance",
            "goal_wakeup_maintenance_task",
        ),
        (
            "cloud_agent.bootstrap.loops.run_goal_scheduling_maintenance",
            "goal_scheduling_maintenance_task",
        ),
        (
            "cloud_agent.bootstrap.loops.run_pending_message_maintenance",
            "pending_message_maintenance_task",
        ),
        (
            "cloud_agent.workers.sandbox_deletion.coordinate_sandbox_deletions",
            "sandbox_deletion_task",
        ),
        ("cloud_agent.workers.sandbox_move_out.coordinate_move_out", "sandbox_move_out_task"),
        ("cloud_agent.workers.attempt_summaries.keep_attempt_summaries", "attempt_summaries_task"),
        ("cloud_agent.workers.agent_memory.maintain_agent_memories", "agent_memory_task"),
        ("cloud_agent.bootstrap.loops.listen", "notification_listener_task"),
        (
            "cloud_agent.bootstrap.loops.run_account_access_enforcement",
            "account_access_task",
        ),
        ("cloud_agent.bootstrap.loops.run_account_broadcasts", "account_broadcast_task"),
        (
            "cloud_agent.workers.running_turn_exceptions.run_running_turn_exceptions",
            "running_turn_exceptions_task",
        ),
        ("cloud_agent.workers.capacity_history.prune_host_capacity_history", "capacity_task"),
        ("cloud_agent.bootstrap.loops.monitor_queue", "queue_monitor_task"),
        ("cloud_agent.bootstrap.loops.maintain_host_sessions", "mcp_maintenance_task"),
    ):
        monkeypatch.setattr(target, _idle(events, label))
    monkeypatch.setattr(
        "cloud_agent.mcp.catalog.McpCatalog.run", _idle_method(events, "mcp_catalog_task")
    )
    monkeypatch.setattr(
        "cloud_agent.workers.profiling_control.ProfilingPolicyWorker.run",
        _idle_method(events, "profiling_policy_task"),
    )

    def build_compute(**_kwargs: object) -> tuple[object, _IdleWorker]:
        return object(), _IdleWorker(events, "compute_resource_task")

    monkeypatch.setattr("cloud_agent.bootstrap.compute.build_compute_runtime", build_compute)

    if maintenance_error:

        async def fail_maintenance(*_args: object, **_kwargs: object) -> None:
            raise RuntimeError(maintenance_error)

        monkeypatch.setattr("cloud_agent.bootstrap.loops.maintain_host_sessions", fail_maintenance)

    _inject(monkeypatch, stage)
    return _Prepared(FastAPI(), pool, clients, events, resets, writer_resets)


def _inject(monkeypatch: pytest.MonkeyPatch, stage: str | None) -> None:
    if stage is None or stage in {"async_client", "reset_writer", "body"}:
        return
    injections: dict[str, tuple[str, Any]] = {
        "storage": ("cloud_agent.storage.assembly.Storage", _boom(stage)),
        "initialize_settings": ("cloud_agent.settings.initialize_settings", _boom(stage)),
        "source_control": (
            "cloud_agent.source_control.source_control_runtime.SourceControlRuntime.from_env",
            _boom(stage),
        ),
        "compute_run": (
            "cloud_agent.bootstrap.compute.build_compute_runtime",
            lambda **_kwargs: (object(), _RaisingWorker(stage)),
        ),
        "mcp_catalog_run": ("cloud_agent.mcp.catalog.McpCatalog.run", _boom(stage)),
        "owner_change_signal": ("cloud_agent.bootstrap.lifespan.OwnerChangeSignal", _boom(stage)),
        "listen": ("cloud_agent.bootstrap.loops.listen", _boom(stage)),
        "measurement_writer": (
            "cloud_agent.measurement.measurement_writer.MeasurementWriter",
            _boom(stage),
        ),
    }
    target, replacement = injections[stage]
    monkeypatch.setattr(target, replacement)


def _running(loops: BackgroundLoops) -> list[str]:
    return [name for name in loop_names(loops) if not loop_task(loops, name).done()]


def _assert_released(prepared: _Prepared, stage: _Stage, caplog: pytest.LogCaptureFixture) -> None:
    assert prepared.pool.closes == 1
    assert prepared.events.count("pool") == 1
    assert prepared.events.count("host") == 1
    assert prepared.events.count("sandbox_managers") == 1
    assert prepared.events.count("http") == (1 if stage.opens_http else 0)
    expected_source_closes = int(stage.background and stage.name not in _BEFORE_SOURCE)
    assert prepared.events.count("source") == expected_source_closes
    if stage.opens_http:
        assert prepared.events.index("host") < prepared.events.index("http")
        assert prepared.events.index("http") < prepared.events.index("pool")
        assert len(prepared.clients) == 1
        assert prepared.clients[0].closed == 1
    else:
        assert prepared.clients == []
    assert len(prepared.resets) == 1
    # Absent when the start failed before it was attached.
    loops = getattr(prepared.app.state, "background_loops", BackgroundLoops())
    assert _running(loops) == []
    assert ("settings_task" in loop_names(loops)) is (stage.name not in _BEFORE_LOOPS)
    if stage.name == "reset_writer":
        assert prepared.writer_resets == [1]
    stopped = "cloud agent control plane stopped" in caplog.text
    assert stopped is stage.stops


@pytest.mark.parametrize("stage", _STAGES, ids=lambda stage: f"{stage.name}-bg-{stage.background}")
async def test_startup_failure_still_releases_the_pool_and_http_client(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, stage: _Stage
) -> None:
    caplog.set_level("INFO", logger="cloud_agent.app")
    prepared = _prepare(monkeypatch, stage=stage.name)

    with pytest.raises(Boom) as caught:
        async with lifespan(prepared.app, background=stage.background):
            if stage.name != "body":
                pytest.fail(f"{stage.name} reached the serving loop")
            raise Boom("body")

    assert str(caught.value) == stage.name
    _assert_released(prepared, stage, caplog)


@pytest.mark.parametrize("background", [False, True])
async def test_successful_shutdown_keeps_its_order(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, background: bool
) -> None:
    """The stop sequence is the one operators already have, including its log."""
    caplog.set_level("INFO", logger="cloud_agent.app")
    prepared = _prepare(monkeypatch)
    expected_tasks = (
        list(_EXPECTED_SHUTDOWN_TASKS) if background else ["settings_task", "mcp_maintenance_task"]
    )

    async with lifespan(prepared.app, background=background):
        await asyncio.sleep(0)
        assert prepared.events == []
        loops = prepared.app.state.background_loops
        assert sorted(_running(loops)) == sorted(loop_names(loops)) == sorted(expected_tasks)

    assert prepared.events == [
        "writer",
        "reset_writer",
        *expected_tasks,
        "host",
        "sandbox_managers",
        *(["source"] if background else []),
        "http",
        "pool",
        "reset_settings",
    ]
    assert prepared.pool.closes == 1
    assert prepared.clients[0].closed == 1
    assert len(prepared.resets) == 1
    assert _running(prepared.app.state.background_loops) == []
    assert "cloud agent control plane stopped" in caplog.text
    started = (
        "cloud agent control plane started" if background else "cloud agent relay listener started"
    )
    assert started in caplog.text


class _Cycle:
    """Garbage that only the cyclic collector can reclaim."""

    def __init__(self) -> None:
        self.cycle = self


async def test_startup_freezes_the_heap_and_shutdown_releases_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Full collections skip what existed at startup, and nothing stays frozen after shutdown."""
    for _ in range(2):
        prepared = _prepare(monkeypatch, freeze_heap=True)
        garbage = _Cycle()
        reclaimed = weakref.ref(garbage)
        async with lifespan(prepared.app, background=True):
            del garbage
            gc.collect()
            # It existed when startup froze the heap, so no collection reaches it.
            assert reclaimed() is not None
        assert gc.get_freeze_count() == 0
        gc.collect()
        assert reclaimed() is None


@pytest.mark.parametrize("providers_answer", [True, False], ids=["answered", "hung"])
async def test_shutdown_waits_for_token_rotations_before_closing_their_client_and_pool(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, providers_answer: bool
) -> None:
    """A rotation in flight may have spent its single-use refresh token: its write needs the pool."""
    caplog.set_level("INFO", logger="cloud_agent.app")
    prepared = _prepare(monkeypatch)
    events = prepared.events
    bound_s = 5.0 if providers_answer else 0.05
    monkeypatch.setattr(
        source_control_runtime,
        "number_setting",
        lambda name: bound_s if name.endswith("_request_timeout_s") else number_setting(name),
    )
    answered = asyncio.Event()

    async def rotation(label: str) -> None:
        await answered.wait()
        await asyncio.sleep(0)  # its fenced write: a round trip after the provider answers
        events.append(label)

    async def close_sandbox_managers() -> None:
        events.append("sandbox_managers")
        if providers_answer:
            answered.set()  # only once shutdown has begun

    monkeypatch.setattr(
        "cloud_agent.sandbox_manager.sandbox_manager_routing.close_sandbox_manager_clients",
        close_sandbox_managers,
    )

    async with lifespan(prepared.app, background=True):
        rotations = [
            asyncio.create_task(rotation("gitlab_rotation")),
            asyncio.create_task(rotation("github_renewal")),
        ]
        monkeypatch.setitem(gitlab_oauth._gitlab_rotations.tasks, "user-gitlab", rotations[0])
        monkeypatch.setitem(github_user_token._renewals.tasks, "user-github", rotations[1])

    drained = [
        record
        for record in caplog.records
        if getattr(record, "event", None) == "source_control_token_rotations_drained"
    ]
    if providers_answer:
        # Both finished while shutdown waited: after it began, before anything closed.
        assert events.index("sandbox_managers") < events.index("gitlab_rotation")
        finished = max(events.index("gitlab_rotation"), events.index("github_renewal"))
        assert finished < events.index("source")
        [summary] = drained
        assert summary.levelname == "INFO"
        assert (summary.gitlab_drained, summary.github_drained) == (1, 1)
    else:
        left_running = [task for task in rotations if not task.done()]
        for task in rotations:
            task.cancel()
        await asyncio.gather(*rotations, return_exceptions=True)
        assert left_running == rotations
        [summary] = drained
        assert summary.levelname == "WARNING"
        assert (summary.gitlab_abandoned, summary.github_abandoned) == (1, 1)
    assert events.index("source") < events.index("http") < events.index("pool")
    assert prepared.pool.closes == 1


@pytest.mark.parametrize("background", [False, True], ids=["relay", "main"])
@pytest.mark.parametrize("issuer_answers", [True, False], ids=["answered", "hung"])
async def test_shutdown_waits_for_mcp_token_refreshes_before_closing_the_pool(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    background: bool,
    issuer_answers: bool,
) -> None:
    """Every listener refreshes MCP tokens: the relay for a tool call, the main API for a Test."""
    caplog.set_level("INFO", logger="cloud_agent.mcp.refresh")
    prepared = _prepare(monkeypatch)
    events = prepared.events
    monkeypatch.setattr(mcp_refresh, "REFRESH_LEASE_SECONDS", 5.0 if issuer_answers else 0.05)
    answered = asyncio.Event()

    async def refresh() -> None:
        await answered.wait()
        await asyncio.sleep(0)  # its fenced write: a round trip after the issuer answers
        events.append("mcp_refresh")

    real_drain = mcp_refresh._refreshes.drain

    async def drain(*, timeout_s: float) -> tuple[int, int]:
        if issuer_answers:
            answered.set()  # only once shutdown waits for it
        return await real_drain(timeout_s=timeout_s)

    monkeypatch.setattr(mcp_refresh._refreshes, "drain", drain)

    async with lifespan(prepared.app, background=background):
        in_flight = asyncio.create_task(refresh())
        monkeypatch.setitem(mcp_refresh._refreshes.tasks, "7", in_flight)

    [summary] = [
        record
        for record in caplog.records
        if getattr(record, "event", None) == "agent_mcp_refreshes_drained"
    ]
    if issuer_answers:
        assert events.index("mcp_refresh") < events.index("http")
        assert (summary.levelname, summary.drained, summary.abandoned) == ("INFO", 1, 0)
    else:
        assert not in_flight.done()
        in_flight.cancel()
        await asyncio.gather(in_flight, return_exceptions=True)
        assert (summary.levelname, summary.drained, summary.abandoned) == ("WARNING", 0, 1)
    assert events.index("http") < events.index("pool")
    assert prepared.pool.closes == 1


async def test_pool_close_failure_does_not_mask_settings_startup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prepared = _prepare(monkeypatch, stage="initialize_settings", pool_error="pool close failed")

    with pytest.raises(Boom) as caught:
        async with lifespan(prepared.app, background=False):
            pytest.fail("settings startup failed open")

    assert str(caught.value) == "initialize_settings"
    assert any("pool close failed" in note for note in caught.value.__notes__)
    assert prepared.pool.closes == 1
    assert len(prepared.resets) == 1
    assert prepared.clients == []
    assert prepared.events.count("http") == 0


async def test_shutdown_step_failure_still_closes_http_and_the_pool(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO", logger="cloud_agent.app")
    prepared = _prepare(
        monkeypatch,
        host_error="host close failed",
        pool_error="pool close failed",
    )

    with pytest.raises(RuntimeError, match="host close failed"):
        async with lifespan(prepared.app, background=False):
            pass

    assert prepared.events.index("host") < prepared.events.index("http")
    assert prepared.events.index("http") < prepared.events.index("pool")
    assert prepared.pool.closes == 1
    assert prepared.clients[0].closed == 1
    assert len(prepared.resets) == 1
    assert any(
        record.exc_info is not None
        and record.exc_info[1] is not None
        and "pool close failed" in str(record.exc_info[1])
        for record in caplog.records
    )


async def test_shutdown_step_failure_does_not_mask_the_request_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prepared = _prepare(monkeypatch, host_error="host close failed", pool_error="pool close failed")

    with pytest.raises(Boom) as caught:
        async with lifespan(prepared.app, background=True):
            raise Boom("request failed")

    assert str(caught.value) == "request failed"
    notes = " ".join(caught.value.__notes__)
    assert "host close failed" in notes
    assert "pool close failed" in notes
    assert prepared.pool.closes == 1
    assert prepared.clients[0].closed == 1


async def test_a_failed_background_task_cannot_skip_later_cleanup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prepared = _prepare(monkeypatch, maintenance_error="maintenance crashed")

    with pytest.raises(Boom) as caught:
        async with lifespan(prepared.app, background=False):
            loops = prepared.app.state.background_loops
            await asyncio.wait([loop_task(loops, "mcp_maintenance_task")])
            raise Boom("request failed")
    assert str(caught.value) == "request failed"
    assert any("maintenance crashed" in note for note in caught.value.__notes__)

    assert loop_task(loops, "settings_task").cancelled()
    assert prepared.pool.closes == 1
    assert prepared.clients[0].closed == 1
    assert prepared.events.index("http") < prepared.events.index("pool")
    assert _running(prepared.app.state.background_loops) == []


async def test_shutdown_cancellation_joins_send_now_before_closing_resources() -> None:
    """Cancellation is restored only after eager handoffs and later cleanup finish."""
    from cloud_agent.application import send_now

    events: list[str] = []
    unwinding = asyncio.Event()
    release = asyncio.Event()

    async def handoff() -> None:
        try:
            await asyncio.Event().wait()
        finally:
            unwinding.set()
            await release.wait()
            events.append("handoff")

    handoff_task = asyncio.create_task(handoff())
    send_now._hand_overs.add(handoff_task)
    handoff_task.add_done_callback(send_now._hand_overs.discard)
    await asyncio.sleep(0)

    async def close_host() -> None:
        events.append("host")

    async def close_sandbox_managers() -> None:
        events.append("sandbox_managers")

    app = FastAPI()
    shutdown = asyncio.create_task(
        lifespan_module._shutdown_lifespan(
            app,
            loops=BackgroundLoops(),
            pool=_Pool(events, None),
            http=None,
            writer=None,
            log_stopped=False,
            close_host=close_host,
            close_sandbox_manager_clients=close_sandbox_managers,
            reset_writer=lambda _writer: None,
            reset_settings=lambda: events.append("reset_settings"),
        )
    )
    await asyncio.wait_for(unwinding.wait(), 1)
    shutdown.cancel()
    await asyncio.sleep(0)
    assert not shutdown.done()

    release.set()
    errors = await asyncio.wait_for(shutdown, 1)

    assert len(errors) == 1
    assert isinstance(errors[0], asyncio.CancelledError)
    assert events.index("handoff") < events.index("pool")
    assert events[-1] == "reset_settings"
    with pytest.raises(asyncio.CancelledError):
        lifespan_module._surface_cleanup_errors(None, errors)


async def test_measurement_writer_cancellation_propagates_after_later_cleanup() -> None:
    """A cancelled writer cannot skip tasks, clients, the pool, or registries."""
    events: list[str] = []
    app = FastAPI()
    writer = type(
        "_Writer",
        (),
        {"shutdown": AsyncMock(side_effect=asyncio.CancelledError())},
    )()

    async def close_host() -> None:
        events.append("host")

    async def close_sandbox_managers() -> None:
        events.append("sandbox_managers")

    errors = await lifespan_module._shutdown_lifespan(
        app,
        loops=BackgroundLoops(),
        pool=_Pool(events, None),
        http=_Client(events),
        writer=writer,
        log_stopped=False,
        close_host=close_host,
        close_sandbox_manager_clients=close_sandbox_managers,
        reset_writer=lambda _writer: events.append("reset_writer"),
        reset_settings=lambda: events.append("reset_settings"),
    )

    assert len(errors) == 1
    assert isinstance(errors[0], asyncio.CancelledError)
    assert events == ["reset_writer", "host", "sandbox_managers", "http", "pool", "reset_settings"]
    with pytest.raises(asyncio.CancelledError):
        lifespan_module._surface_cleanup_errors(None, errors)


async def test_owner_cancellation_while_joining_a_resistant_child_finishes_cleanup() -> None:
    """Owner cancellation is not mistaken for the child's expected cancellation."""
    events: list[str] = []
    first_cancel_seen = asyncio.Event()
    never = asyncio.Event()

    async def resist_first_cancel() -> None:
        try:
            await never.wait()
        except asyncio.CancelledError:
            first_cancel_seen.set()
            await never.wait()

    loops = BackgroundLoops()
    start_loop(loops, "settings_task", resist_first_cancel)
    child = loop_task(loops, "settings_task")
    app = FastAPI()

    async def close_host() -> None:
        events.append("host")

    async def close_sandbox_managers() -> None:
        events.append("sandbox_managers")

    shutdown = asyncio.create_task(
        lifespan_module._shutdown_lifespan(
            app,
            loops=loops,
            pool=_Pool(events, None),
            http=_Client(events),
            writer=None,
            log_stopped=False,
            close_host=close_host,
            close_sandbox_manager_clients=close_sandbox_managers,
            reset_writer=lambda _writer: None,
            reset_settings=lambda: events.append("reset_settings"),
        )
    )
    await asyncio.wait_for(first_cancel_seen.wait(), 1)
    shutdown.cancel()
    errors = await asyncio.wait_for(shutdown, 1)

    assert child.cancelled()
    assert len([error for error in errors if isinstance(error, asyncio.CancelledError)]) == 1
    assert events == ["host", "sandbox_managers", "http", "pool", "reset_settings"]
    with pytest.raises(asyncio.CancelledError):
        lifespan_module._surface_cleanup_errors(None, errors)


async def test_primary_error_survives_owner_cancellation_during_cleanup() -> None:
    """A cancellation in teardown is recorded once without replacing the primary."""
    events: list[str] = []
    primary = Boom("primary")
    first_cancel_seen = asyncio.Event()
    never = asyncio.Event()

    async def resist_first_cancel() -> None:
        try:
            await never.wait()
        except asyncio.CancelledError:
            first_cancel_seen.set()
            await never.wait()

    loops = BackgroundLoops()
    start_loop(loops, "settings_task", resist_first_cancel)
    child = loop_task(loops, "settings_task")
    app = FastAPI()

    async def unwind_primary() -> None:
        try:
            raise primary
        finally:
            errors = await lifespan_module._shutdown_lifespan(
                app,
                loops=loops,
                pool=_Pool(events, None),
                http=_Client(events),
                writer=None,
                log_stopped=False,
                close_host=lambda: None,
                close_sandbox_manager_clients=lambda: None,
                reset_writer=lambda _writer: None,
                reset_settings=lambda: events.append("reset_settings"),
            )
            lifespan_module._surface_cleanup_errors(primary, errors)

    cleanup = asyncio.create_task(unwind_primary())
    await asyncio.wait_for(first_cancel_seen.wait(), 1)
    cleanup.cancel()
    with pytest.raises(Boom) as caught:
        await asyncio.wait_for(cleanup, 1)

    assert caught.value is primary
    cancellation_notes = [note for note in primary.__notes__ if "CancelledError" in note]
    assert len(cancellation_notes) == 1
    assert child.cancelled()
    assert events[-2:] == ["pool", "reset_settings"]


@pytest.mark.parametrize(
    ("background", "attribute", "target"),
    [
        (True, "reaper_task", "cloud_agent.bootstrap.loops.reap_expired_attempts"),
        (False, "mcp_maintenance_task", "cloud_agent.bootstrap.loops.maintain_host_sessions"),
    ],
    ids=["reaper", "mcp-maintenance"],
)
async def test_a_background_task_that_dies_is_reported_when_it_dies(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    background: bool,
    attribute: str,
    target: str,
) -> None:
    """A loop that stops with an error says so then, not first at shutdown."""
    caplog.set_level("INFO", logger="cloud_agent.app")
    prepared = _prepare(monkeypatch)

    async def crash(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError(f"{attribute} crashed")

    monkeypatch.setattr(target, crash)

    with pytest.raises(RuntimeError, match=f"{attribute} crashed"):
        async with lifespan(prepared.app, background=background):
            await asyncio.wait([loop_task(prepared.app.state.background_loops, attribute)])
            await asyncio.sleep(0)
            died = [
                record
                for record in caplog.records
                if getattr(record, "event", "") == "agent_background_task_failed"
            ]
            assert len(died) == 1, "a background task died without a word"
            assert died[0].levelname == "ERROR"
            assert died[0].exc_info is not None
            assert f"{attribute} crashed" in str(died[0].exc_info[1])

    assert prepared.pool.closes == 1


async def test_a_task_shutdown_would_not_stop_is_never_started() -> None:
    """Shutdown finds a loop by its name, so a second one with that name does not start."""
    loops = BackgroundLoops()
    start_loop(loops, "reaper_task", lambda: asyncio.sleep(60))

    started: list[str] = []

    async def loop() -> None:
        started.append("body")

    def work() -> Any:
        started.append("called")
        return loop()

    with pytest.raises(ValueError, match="shutdown order"):
        start_loop(loops, "reaper_task", work)
    await asyncio.sleep(0)
    assert started == []
    assert await end_loops(loops) == []


async def test_a_restarted_loop_is_stopped_in_its_place_and_shutdown_raises_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Shutdown joins the loop that runs now, not the crash it recovered from."""
    monkeypatch.setattr("cloud_agent.bootstrap.background_loops.RESTART_FIRST_S", 0.0)
    prepared = _prepare(monkeypatch)
    run = _idle(prepared.events, "reaper_task")
    restarted = asyncio.Event()
    starts = 0

    async def crash_once(*_args: object) -> None:
        nonlocal starts
        starts += 1
        if starts == 1:
            raise RuntimeError("reaper crashed")
        restarted.set()
        await run()

    monkeypatch.setattr("cloud_agent.bootstrap.loops.reap_expired_attempts", crash_once)

    async with lifespan(prepared.app, background=True):
        await asyncio.wait_for(restarted.wait(), 5)
        loops = prepared.app.state.background_loops
        states = {state.name: state for state in loops.states()}
        assert set(states) == set(_EXPECTED_SHUTDOWN_TASKS)
        assert states["reaper_task"].alive
        assert states["reaper_task"].restarts == 1
        assert not loop_task(loops, "reaper_task").done()

    assert starts == 2
    assert [event for event in prepared.events if event.endswith("_task")] == list(
        _EXPECTED_SHUTDOWN_TASKS
    )
    assert _running(prepared.app.state.background_loops) == []
