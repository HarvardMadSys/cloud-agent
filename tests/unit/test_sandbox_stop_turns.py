"""Stops the control plane asks for: each stops its container when its archive can be uploaded."""

from __future__ import annotations

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any

import pytest
from httpx import ASGITransport, AsyncClient, Response
from tests.support.archive_policy import hooked_supervisor
from tests.support.sandbox_manager_stand_ins import manager_app
from tests.unit.test_shared_session_supervisor import _Manager
from tests.unit.test_shared_session_supervisor_archive_worker import (
    _groups,
    _idle_groups,
    _Uploads,
    _wait_until,
)

from cloud_agent_host.archive.sandbox_capture_gate import CaptureGate
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.session_lifecycle import SessionInTransition, SessionLeaseLost
from cloud_agent_host.supervisor import final_archive_worker
from cloud_agent_host.supervisor.final_archive_worker import FinalArchiveWorker

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec
    from cloud_agent_host.supervisor.shared_session_supervisor import SharedSessionSupervisor


class _Host:
    """Four idle chats on one host, and the stops its runner sends at once."""

    def __init__(self, upload: Callable[..., None], manager: _Manager | None = None) -> None:
        self.manager = manager or _Manager()
        self.supervisor: SharedSessionSupervisor = hooked_supervisor(
            self.manager, prepare_final=lambda *_args: None, stopped=upload
        )
        self.specs = _groups(4)
        _idle_groups(self.manager, self.supervisor, self.specs)
        self.requests = ThreadPoolExecutor(4)

    def stop(self, spec: ChatSandboxSpec) -> Any:
        return self.requests.submit(
            self.supervisor.stop_in_turn,
            spec.thread_id,
            generation=1,
            activation_generation=0,
            reason="orphaned_attempt",
            member_activation_generations={spec.thread_id: self.activation(spec)},
        )

    def activation(self, spec: ChatSandboxSpec) -> int:
        group = self.supervisor.state.groups[spec.sandbox_id]
        return group.members[spec.thread_id].activation_generation

    def running(self) -> list[str]:
        return [
            spec.sandbox_id
            for spec in self.specs
            if self.manager.items[spec.container_name].running
        ]


@pytest.fixture
def uploads() -> Iterator[_Uploads]:
    held = _Uploads()
    yield held
    held.release.set()


def test_each_archive_has_its_whole_time_when_several_sandboxes_stop() -> None:
    """The host has one capture slot, and waiting for it counts against an archive's time."""
    gate = CaptureGate()
    stored: list[str] = []

    def upload(spec: ChatSandboxSpec, *_args: Any) -> None:
        slot = gate.acquire(timeout=0.4)
        if slot is None:
            raise SandboxError("sandbox archive operation timed out")
        time.sleep(0.25)
        gate.release(slot)
        stored.append(spec.sandbox_id)

    host = _Host(upload)
    for stop in [host.stop(spec) for spec in host.specs]:
        stop.result(10)
    host.supervisor.quiesce()

    assert sorted(stored) == [spec.sandbox_id for spec in host.specs]
    assert host.supervisor.shutdown_archive_candidate_count() == 0


def test_a_chat_whose_stop_waits_still_takes_a_message(uploads: _Uploads) -> None:
    host = _Host(uploads)
    first, second = host.specs[:2]
    host.stop(first).result(10)
    assert _wait_until(lambda: uploads.entered)
    waiting = host.stop(second)
    time.sleep(0.1)
    assert second.sandbox_id in host.running()

    token, _ = host.supervisor.operation_opened(second.thread_id)
    group = host.supervisor.state.groups[second.sandbox_id]
    with host.supervisor.state.lock:
        # As an acquire for a new message leaves it.
        group.members[second.thread_id].activation_generation += 1
    host.supervisor.operation_closed(second.thread_id, token)
    uploads.release.set()

    with pytest.raises(SessionLeaseLost, match="changed after stop request"):
        waiting.result(10)
    assert second.sandbox_id in host.running()
    host.supervisor.quiesce()
    assert uploads.stored == [first.sandbox_id]


def test_a_stop_that_gets_no_turn_leaves_its_container_up(
    monkeypatch: pytest.MonkeyPatch, uploads: _Uploads
) -> None:
    monkeypatch.setattr(final_archive_worker, "_TURN_WAIT_S", 0.1)
    host = _Host(uploads)
    host.stop(host.specs[0]).result(10)

    with pytest.raises(SessionInTransition, match="another shared sandbox is being archived"):
        host.stop(host.specs[1]).result(10)

    assert host.specs[1].sandbox_id in host.running()


def test_a_container_that_does_not_stop_holds_up_the_others_for_a_moment(
    monkeypatch: pytest.MonkeyPatch, uploads: _Uploads
) -> None:
    monkeypatch.setattr(final_archive_worker, "_TURN_HOLD_S", 0.2)
    stopping, answer = threading.Event(), threading.Event()

    class HungDocker(_Manager):
        def stop(self, spec: ChatSandboxSpec, **kwargs: Any) -> Any:
            if spec.sandbox_id == "asbx_g0":
                stopping.set()
                answer.wait(10)
            return super().stop(spec, **kwargs)

    uploads.release.set()
    host = _Host(uploads, HungDocker())
    hung = host.stop(host.specs[0])
    assert stopping.wait(10)
    began = time.monotonic()

    for spec in host.specs[1:]:
        host.stop(spec).result(10)

    assert 0.1 < time.monotonic() - began < 5
    assert host.running() == ["asbx_g0"]
    answer.set()
    hung.result(10)
    host.supervisor.quiesce()
    assert len(uploads.stored) == 4


def test_the_finals_of_a_dead_thread_hold_up_no_stop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(threading, "excepthook", lambda _args: None)
    finished: list[Any] = []

    def finish(final: Any) -> None:
        finished.append(final)
        if final == "ends the thread":
            raise SystemExit

    worker = FinalArchiveWorker(finish)
    worker.hand_off("ends the thread")  # type: ignore[arg-type]
    assert worker._thread is not None
    worker._thread.join(10)
    worker._unfinished += 1  # a final it did not reach

    with worker.turn():
        worker.hand_off("next")  # type: ignore[arg-type]

    assert _wait_until(lambda: finished == ["ends the thread", "next"])


def test_a_closing_worker_gives_no_turn(uploads: _Uploads) -> None:
    host = _Host(uploads)
    host.stop(host.specs[0]).result(10)
    waiting = host.stop(host.specs[1])
    time.sleep(0.05)
    closing = threading.Thread(target=host.supervisor.quiesce)
    closing.start()

    with pytest.raises(SessionInTransition):
        waiting.result(10)

    uploads.release.set()
    closing.join(10)
    assert uploads.stored == [host.specs[0].sandbox_id]


@pytest.mark.asyncio
async def test_a_stop_that_waits_does_not_hold_up_the_managers_shutdown(uploads: _Uploads) -> None:
    """The shutdown first waits for every request, and its time runs out in half a minute."""
    host = _Host(uploads)
    app = manager_app(host.supervisor)  # type: ignore[arg-type]
    lifespan = app.router.lifespan_context(app)
    await lifespan.__aenter__()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://manager") as client:

        async def stop(spec: ChatSandboxSpec) -> Response:
            return await client.post(
                f"/shared-sandboxes/{spec.thread_id}/stop-idle",
                headers={"X-Agent-Workspace-Token": "sandbox-manager-secret"},
                json={
                    "generation": 1,
                    "activation_generation": 0,
                    "reason": "orphaned_attempt",
                    "member_activation_generations": {spec.thread_id: host.activation(spec)},
                },
            )

        assert (await stop(host.specs[0])).status_code == 200
        waiting = asyncio.ensure_future(stop(host.specs[1]))
        await asyncio.sleep(0.1)
        assert not waiting.done()

        closing = asyncio.ensure_future(lifespan.__aexit__(None, None, None))
        refused = await asyncio.wait_for(waiting, timeout=5)

    assert refused.status_code == 409
    assert "another shared sandbox is being archived" in refused.text
    assert host.specs[1].sandbox_id in host.running()
    uploads.release.set()
    await asyncio.wait_for(closing, timeout=10)
    assert uploads.stored == [host.specs[0].sandbox_id]
