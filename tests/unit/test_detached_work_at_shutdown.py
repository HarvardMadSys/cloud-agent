"""Work that goes on without a request ends before the shutdown closes what it uses."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from starlette.requests import Request

from cloud_agent.api import admin_token_access
from cloud_agent.api._progress_answer import answer_with_progress
from cloud_agent.application import send_now
from cloud_agent.application.detached_work import start_detached
from cloud_agent.bootstrap import lifespan as lifespan_module
from cloud_agent.bootstrap.background_loops import BackgroundLoops
from cloud_agent.workers.stop_notice import StopNotice

if TYPE_CHECKING:
    from collections.abc import Callable

_AT_ONCE_S = 5


class _Shutdown:
    """The control plane's shutdown, with what the work under test does recorded beside it."""

    def __init__(self) -> None:
        self.events: list[str] = []
        self.go_on = asyncio.Event()

    async def work(self) -> None:
        """Take until the shutdown waits, then use what the shutdown is about to close."""
        await self.go_on.wait()
        self.events.append("work")

    def _closes(self, name: str) -> Callable[[], Any]:
        async def close() -> None:
            self.events.append(name)

        return close

    async def run(self) -> list[BaseException]:
        """Shut down, letting the work go on only once the shutdown has begun."""
        asyncio.get_running_loop().call_later(0.02, self.go_on.set)
        return await asyncio.wait_for(
            lifespan_module._shutdown_lifespan(
                FastAPI(),
                loops=BackgroundLoops(),
                pool=SimpleNamespace(close=self._closes("pool")),
                http=None,
                writer=None,
                log_stopped=False,
                close_host=self._closes("host"),
                close_sandbox_manager_clients=self._closes("sandbox_managers"),
                reset_writer=lambda _writer: None,
                reset_settings=lambda: None,
            ),
            _AT_ONCE_S,
        )


@pytest.fixture
async def shutdown() -> _Shutdown:
    return _Shutdown()


async def test_the_alert_about_the_shared_admin_token_is_sent(
    shutdown: _Shutdown, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def deliver(_event: str, _details: dict[str, str]) -> None:
        await shutdown.work()

    monkeypatch.setenv("AGENT_ALERT_WEBHOOK_URL", "https://hooks.example.test/alert")
    monkeypatch.setattr("cloud_agent.deployment.operational_health.deliver_event", deliver)
    admin_token_access._alert("203.0.113.9", {"method": "POST", "route": "/admin/agent/servers"})

    assert await shutdown.run() == []

    assert shutdown.events == ["work", "host", "sandbox_managers", "pool"]


async def test_a_message_on_its_way_to_its_host_arrives_and_a_waiting_one_is_left(
    shutdown: _Shutdown, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def hand_over(*_args: Any, **_kwargs: Any) -> None:
        await shutdown.work()

    monkeypatch.setattr(send_now, "hand_over", hand_over)
    jobs = {
        "ajob_running": {"state": "running", "current_attempt_id": 7},
        "ajob_queued": {"state": "queued", "current_attempt_id": None},
    }
    message = {"id": "apmsg_1", "thread_id": "athr_1", "revision": 2, "prompt": "and the tests"}
    messages = SimpleNamespace(
        claim_send_now_handoff=AsyncMock(return_value={"message": message, "attempt_id": 7}),
        mark_send_now_handoff_accepted=AsyncMock(
            side_effect=lambda **_kwargs: shutdown.events.append("accepted")
        ),
    )
    store: Any = SimpleNamespace(
        conversation_queries=SimpleNamespace(get_job=AsyncMock(side_effect=jobs.get)),
        pending_messages=messages,
        host_pool=None,
    )
    for job_id in jobs:
        send_now.start_send_now_handover(
            send_now.wait_for_handoff(store, job_id=job_id, message=message)  # type: ignore[arg-type]
        )
    await asyncio.sleep(0.01)

    assert await shutdown.run() == []

    assert shutdown.events == ["work", "accepted", "host", "sandbox_managers", "pool"]
    messages.claim_send_now_handoff.assert_awaited_once()
    assert not send_now._hand_overs


class _Answer(BaseModel):
    saved: bool = True


async def test_slow_work_whose_client_has_left_ends(shutdown: _Shutdown) -> None:
    async def work(report: Any) -> _Answer:
        report({"step": "waiting"})
        await shutdown.work()
        return _Answer()

    request = Request({"type": "http", "path": "/", "headers": [(b"accept", b"text/event-stream")]})
    response = await answer_with_progress(request, work)
    assert isinstance(response, StreamingResponse)
    frames: Any = response.body_iterator
    assert "waiting" in await anext(frames)
    await frames.aclose()

    assert await shutdown.run() == []

    assert shutdown.events == ["work", "host", "sandbox_managers", "pool"]


async def test_work_gets_only_what_is_left_of_the_time_since_the_signal(
    shutdown: _Shutdown, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Open requests may have used it all, and the time until the kill is counted from there."""
    notice = StopNotice()
    monkeypatch.setattr(lifespan_module, "STOP_NOTICE", notice)
    monkeypatch.setattr(lifespan_module, "DETACHED_WORK_S", 0.1)
    assert notice.left_of(0.1) == 0.1
    notice.give()
    await asyncio.sleep(0.11)
    notice.give()
    assert notice.left_of(0.1) == 0
    stuck = start_detached(asyncio.Event().wait())

    assert await shutdown.run() == []

    assert shutdown.events == ["host", "sandbox_managers", "pool"]
    assert not stuck.done()
    stuck.cancel()
