"""``GET /readyz`` says whether the database answers, the essential loops run and turns can start."""

from __future__ import annotations

import asyncio
import inspect
import time
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import httpx

from cloud_agent.app import create_app
from cloud_agent.bootstrap.background_loops import LoopState
from cloud_agent.bootstrap.lifespan import _SHUTDOWN_TASK_ATTRS
from cloud_agent.bootstrap.readiness import ESSENTIAL_LOOPS, Readiness, unconfigured_execution
from cloud_agent.deployment import operational_health
from cloud_agent.tokens import ENV_SIGNING_SECRET

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import pytest

_READY = {"status": "ready", "failed": []}


async def _answers() -> None:
    return None


async def _refuses() -> None:
    raise ConnectionRefusedError("db.internal:5432 refused")


async def _hangs() -> None:
    await asyncio.Event().wait()


def _readiness(
    ask: Callable[[], Awaitable[None]] = _answers, dead: str | None = None, **options: Any
) -> Readiness:
    states = [LoopState(name=name, alive=name != dead, restarts=0) for name in _SHUTDOWN_TASK_ATTRS]
    loops: Any = SimpleNamespace(states=lambda: states)
    options.setdefault("unconfigured", list)
    return Readiness(ask, loops, **options)


async def _get(readiness: Readiness, path: str = "/readyz") -> httpx.Response:
    app = create_app()
    app.state.readiness = readiness
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get(path)


async def test_ready_when_the_database_answers_and_the_loops_run() -> None:
    response = await _get(_readiness())
    assert (response.status_code, response.json()) == (200, _READY)
    assert response.headers["cache-control"] == "no-store"


async def test_a_dead_database_is_named_without_its_error() -> None:
    response = await _get(_readiness(_refuses))
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "failed": ["database"]}


async def test_a_dead_essential_loop_is_reported_without_its_name() -> None:
    response = await _get(_readiness(dead="settings_task"))
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "failed": ["background_loops"]}


async def test_a_dead_loop_that_is_not_essential_leaves_it_ready() -> None:
    response = await _get(_readiness(dead="mcp_catalog_task"))
    assert (response.status_code, response.json()) == (200, _READY)


async def test_every_failed_check_is_named() -> None:
    response = await _get(_readiness(_refuses, dead="reaper_task"))
    assert response.json()["failed"] == ["database", "background_loops"]


async def test_liveness_does_not_follow_readiness() -> None:
    response = await _get(_readiness(_refuses, dead="reaper_task"), "/healthz")
    assert (response.status_code, response.json()) == (200, {"status": "ok"})


async def test_essential_loops_are_loops_the_lifespan_starts() -> None:
    assert set(_SHUTDOWN_TASK_ATTRS) >= ESSENTIAL_LOOPS


def test_nothing_shipped_restarts_or_cuts_off_the_control_plane_because_of_it() -> None:
    """Requests are still served while a background loop fails, so only a person is told."""
    deploy = Path(__file__).resolve().parents[2] / "deploy"
    acting = [
        f"{path.relative_to(deploy)}:{number}"
        for path in sorted(deploy.rglob("*"))
        if path.is_file() and "monitoring" not in path.parts and path.suffix != ".md"
        for number, line in enumerate(path.read_text(errors="replace").splitlines(), 1)
        if "readyz" in line and not line.lstrip().startswith("#")
    ]
    assert acting == []


async def test_a_question_that_resists_cancellation_holds_nobody_past_the_timeout() -> None:
    """A connection that stopped answering can take longer to give up than to ask."""
    release = asyncio.Event()
    asked = 0

    async def stuck() -> None:
        nonlocal asked
        asked += 1
        try:
            await asyncio.Event().wait()
        finally:
            await release.wait()

    readiness = _readiness(stuck, timeout_seconds=0.05, ttl_seconds=0)
    began = time.monotonic()
    first = await asyncio.gather(*(readiness.failed_checks() for _ in range(20)))
    # The same question is still being given up: its deadline has passed.
    second = await readiness.failed_checks()
    assert time.monotonic() - began < 2
    assert set(first) == {("database",)}
    assert second == ("database",)
    assert asked == 1

    release.set()
    probe = readiness._probe
    assert probe is not None
    await asyncio.wait([probe], timeout=1)
    readiness._ask = _answers
    assert await readiness.failed_checks() == ()


async def test_many_callers_share_one_question_for_a_second() -> None:
    now = 100.0
    asked = 0

    async def ask() -> None:
        nonlocal asked
        asked += 1
        await asyncio.sleep(0)

    readiness = _readiness(ask, ttl_seconds=1.0, clock=lambda: now)
    await asyncio.gather(*(readiness.failed_checks() for _ in range(50)))
    now += 0.9
    await readiness.failed_checks()
    assert asked == 1
    now += 0.1
    await readiness.failed_checks()
    assert asked == 2


async def test_a_caller_that_leaves_does_not_end_the_question_for_the_others() -> None:
    answer = asyncio.Event()

    async def ask() -> None:
        await answer.wait()

    readiness = _readiness(ask)
    leaving = asyncio.create_task(readiness.failed_checks())
    staying = asyncio.create_task(readiness.failed_checks())
    await asyncio.sleep(0)
    leaving.cancel()
    await asyncio.wait([leaving])
    answer.set()
    assert await staying == ()


async def test_the_log_names_the_stopped_loop_once_per_change(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO", logger="cloud_agent.app")
    readiness = _readiness(dead="reaper_task")
    await readiness.failed_checks()
    await readiness.failed_checks()
    [record] = [r for r in caplog.records if getattr(r, "event", "") == "agent_not_ready"]
    assert record.stopped_loops == ["reaper_task"]


async def test_an_empty_sandbox_manager_credential_is_not_ready(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No claim can succeed, so no turn starts, however healthy the rest is (#1532)."""
    monkeypatch.setenv(ENV_SIGNING_SECRET, "a-signing-key-only-this-test-uses")
    monkeypatch.delenv(operational_health.ENV_SANDBOX_MANAGER_TOKEN, raising=False)
    readiness = _readiness(unconfigured=unconfigured_execution)
    response = await _get(readiness)
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "failed": ["execution"]}

    monkeypatch.setenv(operational_health.ENV_SANDBOX_MANAGER_TOKEN, "saved-in-admin-settings")
    response = await _get(readiness)
    assert (response.status_code, response.json()) == (200, _READY)


async def test_a_credential_only_the_environment_holds_is_still_not_ready(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The saved setting wins, so an empty one hides the environment's value."""
    monkeypatch.setenv(ENV_SIGNING_SECRET, "a-signing-key-only-this-test-uses")
    monkeypatch.setenv(operational_health.ENV_SANDBOX_MANAGER_TOKEN, "only-in-the-environment")
    monkeypatch.setattr(operational_health, "setting_env", lambda _name, default=None: "")
    response = await _get(_readiness(unconfigured=unconfigured_execution))
    assert response.status_code == 503
    assert response.json()["failed"] == ["execution"]
    assert "only-in-the-environment" not in response.text


async def test_the_control_plane_checks_its_execution_configuration_by_default() -> None:
    """The lifespan builds its readiness without naming the check, so the default is it."""
    default = inspect.signature(Readiness).parameters["unconfigured"].default
    assert default is unconfigured_execution


async def test_the_log_names_what_is_unconfigured(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("INFO", logger="cloud_agent.app")
    readiness = _readiness(unconfigured=lambda: ["sandbox_manager_credential_missing"])
    await readiness.failed_checks()
    [record] = [r for r in caplog.records if getattr(r, "event", "") == "agent_not_ready"]
    assert record.failed == ["execution"]
    assert record.unconfigured == ["sandbox_manager_credential_missing"]
