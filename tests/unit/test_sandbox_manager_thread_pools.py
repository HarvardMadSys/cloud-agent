"""Which threads the sandbox manager's requests hold while they wait."""

from __future__ import annotations

import asyncio
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import anyio.to_thread
import pytest
from httpx import ASGITransport, AsyncClient
from tests.support.sandbox_manager_stand_ins import (
    QuestionlessTurn,
    SharedSupervisor,
    deliver_archive_policy,
    manager_app,
)
from tests.unit.test_agent_sandbox_manager import _ArchiveController

from cloud_agent_host.container.sandbox import ProcessBackend, SandboxError
from cloud_agent_host.manager_api.models import SharedTurnRequest
from cloud_agent_host.sandbox_manager import create_app
from cloud_agent_host.supervisor.group_archive_policy import ControllerArchivePolicy
from cloud_agent_shared.environment import BoundEnvironment, environment_payload
from cloud_agent_shared.environment_snapshots import snapshot_object_key

TOKEN = "sandbox-manager-secret"
AUTH = {"X-Agent-Workspace-Token": TOKEN}
IDENTITY = {
    "sandbox_id": "asbx_shared",
    "generation": 3,
    "origin_thread_id": "athr_source",
    "runtime_id": "claude-code",
    "runtime_version": "2.1.220",
    "sandbox_image_digest": "sha256:image",
    "expected_container_id": "container-shared",
    "resident_slot_capacity": 8,
    "memory_limit": "4g",
    "cpu_limit": "2",
    "stop_timeout_s": 10,
    "members": [
        {
            "thread_id": "athr_source",
            "native_session_id": "native-source",
            "context_status": "live",
            "activation_generation": 4,
            "process_generation": 2,
            "residency_generation": 7,
            "resident_state": "live",
            "resident_slot_id": 0,
            "last_settled_job_id": "ajob_source",
        }
    ],
}


async def _until(condition, timeout: float = 10.0) -> bool:
    """Whether ``condition`` holds within ``timeout``, polled on the loop, not on a thread."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not condition():
        if loop.time() > deadline:
            return False
        await asyncio.sleep(0.01)
    return True


class _QuietTurn(QuestionlessTurn):
    """A turn whose CLI says nothing until the turn is aborted."""

    def __init__(self, listening: list[None]) -> None:
        self._listening = listening
        self.aborted = threading.Event()

    def lines(self):
        self._listening.append(None)
        self.aborted.wait(30)
        yield from ()


def _quiet_supervisor() -> tuple[SharedSupervisor, list[None], list[_QuietTurn]]:
    supervisor = SharedSupervisor()
    listening: list[None] = []
    turns: list[_QuietTurn] = []

    def start_turn(*_args, **_kwargs) -> _QuietTurn:
        turn = _QuietTurn(listening)
        turns.append(turn)
        return turn

    supervisor.start_turn = start_turn  # type: ignore[attr-defined]
    supervisor.abort_turn = lambda _thread_id, _token, turn: turn.aborted.set()  # type: ignore[attr-defined]
    return supervisor, listening, turns


class _Reader:
    """A runner reading one turn stream over the app's ASGI interface until it hangs up."""

    def __init__(self, app) -> None:
        self._body = json.dumps({"token": "lease", "prompt": "work", "model": "model"}).encode()
        self._gone = asyncio.Event()
        self._requested = False
        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/shared-sandboxes/athr_source/turn",
            "raw_path": b"/shared-sandboxes/athr_source/turn",
            "root_path": "",
            "query_string": b"",
            "headers": [
                (b"x-agent-workspace-token", TOKEN.encode()),
                (b"content-type", b"application/json"),
            ],
            "client": ("127.0.0.1", 50000),
            "server": ("sandbox-manager", 80),
        }
        self.serving = asyncio.ensure_future(app(scope, self._receive, self._send))

    async def _receive(self) -> dict[str, object]:
        if not self._requested:
            self._requested = True
            return {"type": "http.request", "body": self._body, "more_body": False}
        await self._gone.wait()
        return {"type": "http.disconnect"}

    async def _send(self, message: dict[str, object]) -> None:
        if message["type"] == "http.response.start":
            assert message["status"] == 200

    async def hang_up(self) -> None:
        self._gone.set()
        await asyncio.wait_for(self.serving, timeout=10)


def _feeding_threads() -> list[threading.Thread]:
    return [thread for thread in threading.enumerate() if thread.name == "shared-turn-frames"]


@pytest.mark.asyncio
async def test_with_48_idle_turn_streams_open_a_request_waits_on_no_pool_thread():
    """Forty-eight quiet turns leave anyio's pool alone, and a request needs none of it."""
    supervisor, listening, turns = _quiet_supervisor()
    app = manager_app(supervisor)
    limiter = anyio.to_thread.current_default_thread_limiter()
    readers = [_Reader(app) for _ in range(48)]
    hold = threading.Event()
    holders: list[asyncio.Future[bool]] = []
    try:
        assert await _until(lambda: len(listening) == len(readers))
        await asyncio.sleep(0.3)  # past one of each stream's waits on its silent CLI
        assert limiter.borrowed_tokens == 0
        assert _feeding_threads()

        holders = [
            asyncio.ensure_future(anyio.to_thread.run_sync(hold.wait))
            for _ in range(int(limiter.total_tokens))
        ]
        while limiter.borrowed_tokens < limiter.total_tokens:
            await asyncio.sleep(0.01)
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://sandbox_manager"
        ) as client:
            response = await asyncio.wait_for(
                client.get("/shared-sandboxes/athr_source", headers=AUTH), timeout=5
            )
        assert response.status_code == 200
        assert response.json()["thread_id"] == "athr_source"
    finally:
        hold.set()
        await asyncio.gather(*holders)
        await asyncio.gather(*(reader.hang_up() for reader in readers))

    assert all(turn.aborted.is_set() for turn in turns)
    assert _feeding_threads() == []


@pytest.mark.asyncio
async def test_a_reader_gone_before_the_frames_start_aborts_the_turn_with_no_thread():
    """A runner gone before its first frame: the response's end aborts the turn, as before."""
    supervisor, listening, turns = _quiet_supervisor()
    endpoint = next(
        route.endpoint
        for route in manager_app(supervisor).routes
        if getattr(route, "path", None) == "/shared-sandboxes/{thread_id}/turn"
    )
    response = await endpoint(
        "athr_source", SharedTurnRequest(token="lease", prompt="work", model="model")
    )
    sent: list[object] = []

    async def receive() -> dict[str, object]:
        await asyncio.sleep(0.05)
        return {"type": "http.disconnect"}

    async def send(message: dict[str, object]) -> None:
        # The runner is gone: not even the response's start reaches it.
        sent.append(message["type"])
        await asyncio.Event().wait()

    await asyncio.wait_for(
        response({"type": "http", "asgi": {"spec_version": "2.3"}}, receive, send), timeout=5
    )

    assert sent == ["http.response.start"]
    assert listening == []
    assert turns[0].aborted.is_set()
    assert _feeding_threads() == []


def _snapshot_ref() -> dict[str, object]:
    owner, snapshot_id = "b" * 64, "a" * 32
    return {
        "snapshot_id": snapshot_id,
        "owner": owner,
        "object_key": snapshot_object_key(owner, snapshot_id),
        "sha256": "c" * 64,
        "size_bytes": 1,
        "base_image": "ghcr.io/example/sandbox@sha256:" + "d" * 64,
        "source_sha": "e" * 40,
        "built_at": "2026-12-01T00:00:00Z",
    }


@pytest.mark.asyncio
async def test_archive_and_restore_calls_leave_the_default_executor_to_turn_starts(
    monkeypatch: pytest.MonkeyPatch,
):
    """Calls waiting for the archive service's capture slot hold none of the loop's executor."""
    default_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="loop-default")
    asyncio.get_running_loop().set_default_executor(default_executor)
    archive = _ArchiveController([])
    supervisor = SharedSupervisor(archive_policy=ControllerArchivePolicy(archive))  # type: ignore[arg-type]
    slot = threading.Event()
    waited_on: list[str] = []

    def wait_for_the_slot() -> None:
        waited_on.append(threading.current_thread().name)
        assert slot.wait(10)

    def capture_initial_archive(*_args, **_kwargs) -> dict[str, object]:
        wait_for_the_slot()
        return {"enabled": True, "stored": True}

    leased = supervisor.acquire

    def acquire(spec, *, environment_snapshot=None, **kwargs):
        assert environment_snapshot is not None
        wait_for_the_slot()
        return leased(spec, **kwargs)

    class Turn(QuestionlessTurn):
        @staticmethod
        def lines():
            yield SimpleNamespace(event_type="message", payload={"text": "hi"}, raw_line="hi")

        @staticmethod
        def wait():
            return SimpleNamespace(
                status="completed",
                final_output="hi",
                exit_code=0,
                native_turn_settled=True,
            )

        @staticmethod
        def stderr_text() -> str:
            return ""

    supervisor.capture_initial_archive = capture_initial_archive  # type: ignore[attr-defined]
    supervisor.acquire = acquire  # type: ignore[method-assign]
    supervisor.start_turn = lambda *_args, **_kwargs: Turn()  # type: ignore[attr-defined]
    supervisor.complete_turn = lambda *_args, **_kwargs: None  # type: ignore[attr-defined]
    app = create_app(
        backend=ProcessBackend(acknowledged_unsafe=True),
        token=TOKEN,
        shared_session_supervisor=supervisor,  # type: ignore[arg-type]
        sandbox_archive_controller=archive,  # type: ignore[arg-type]
    )
    initial = {**IDENTITY, "token": "lease", "preparation_id": "ajob_initial", "base_sha": "a" * 40}
    restoring = {
        **IDENTITY,
        "owner": "attempt:1",
        "activation_generation": 4,
        "environment_snapshot": _snapshot_ref(),
    }
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://sandbox_manager"
    ) as client:
        await deliver_archive_policy(client, TOKEN)
        archive_calls = [
            asyncio.ensure_future(
                client.post(
                    "/shared-sandboxes/athr_source/archive-initial", headers=AUTH, json=initial
                )
            )
            for _ in range(2)
        ]
        archive_calls.append(
            asyncio.ensure_future(
                client.post("/shared-sandboxes/athr_source/acquire", headers=AUTH, json=restoring)
            )
        )
        try:
            assert await _until(lambda: len(waited_on) == len(archive_calls), timeout=5)
            # All three still wait for the slot, and a turn starts and ends.
            turn = await asyncio.wait_for(
                client.post(
                    "/shared-sandboxes/athr_source/turn",
                    headers=AUTH,
                    json={"token": "lease", "prompt": "work", "model": "model"},
                ),
                timeout=5,
            )
            frames = [json.loads(line) for line in turn.text.splitlines() if line]
            assert [frame["kind"] for frame in frames] == ["event", "result"]
            assert not any(call.done() for call in archive_calls)
        finally:
            slot.set()
            answers = await asyncio.gather(*archive_calls, return_exceptions=True)
            default_executor.shutdown(wait=False)

    assert [getattr(answer, "status_code", answer) for answer in answers] == [200, 200, 200]
    assert all(name.startswith("sandbox-archive") for name in waited_on)


@pytest.mark.asyncio
async def test_preparations_and_stops_leave_the_default_executor_to_their_cancel():
    """Long preparations and stops hold none of the threads a cancel or an interrupt needs."""
    default_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="loop-default")
    asyncio.get_running_loop().set_default_executor(default_executor)
    supervisor = SharedSupervisor()
    cancelled = threading.Event()
    waited_on: list[str] = []

    def wait_for_the_cancel(*_args, **_kwargs) -> None:
        waited_on.append(threading.current_thread().name.rpartition("_")[0])
        assert cancelled.wait(10)
        raise SandboxError("cancelled")

    supervisor.prepare_environment = wait_for_the_cancel  # type: ignore[attr-defined]
    supervisor.stop_if_idle = wait_for_the_cancel  # type: ignore[attr-defined]
    supervisor.cancel_environment = lambda *_args: cancelled.set()  # type: ignore[attr-defined]
    app = manager_app(supervisor)
    environment = environment_payload(
        BoundEnvironment(binding_id="bind-1", setup_script="sleep 900")
    )
    workspace, group = "/workspaces/athr_source", "/shared-sandboxes/athr_source"
    long_calls = [
        (f"{workspace}/environment/prepare", {"environment": environment}),
        (f"{workspace}/environment/prepare", {"environment": environment}),
        (f"{workspace}/terminals", {"environment": environment}),
        (f"{group}/stop-idle", {"generation": 1, "activation_generation": 1}),
        (f"{group}/stop-idle", {"generation": 1, "activation_generation": 1}),
    ]
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://sandbox_manager"
    ) as client:
        calls = [
            asyncio.ensure_future(client.post(path, headers=AUTH, json=body))
            for path, body in long_calls
        ]
        try:
            assert await _until(lambda: len(waited_on) == len(calls), timeout=5)
            cancel = await asyncio.wait_for(
                client.post(
                    f"{workspace}/environment/cancel",
                    headers=AUTH,
                    params={"activation_owner": "lease"},
                ),
                timeout=5,
            )
            assert cancel.json() == {"cancelled": True}
        finally:
            cancelled.set()
            await asyncio.gather(*calls, return_exceptions=True)
            default_executor.shutdown(wait=False)

    assert sorted(waited_on) == ["environment-preparation"] * 3 + ["sandbox-stop"] * 2


@pytest.mark.asyncio
async def test_shutdown_waits_for_a_preparation_and_closes_its_pool():
    """A preparation whose request is gone still ends before what it uses is stopped."""
    supervisor = SharedSupervisor()
    started, release = threading.Event(), threading.Event()
    pools: list[ThreadPoolExecutor] = []

    def prepare(*_args, **_kwargs) -> dict[str, object]:
        started.set()
        assert release.wait(10)
        supervisor.events.append("prepared")
        return {}

    supervisor.prepare_environment = prepare  # type: ignore[attr-defined]
    app = manager_app(supervisor)
    context = next(
        route.endpoint.__self__._context
        for route in app.routes
        if getattr(route, "path", None) == "/workspaces/{workspace_id}/environment/prepare"
    )
    pools += [context.preparation_pool, context.stop_pool]
    call = asyncio.ensure_future(
        context.endpoint_calls.run_on(context.preparation_pool, supervisor.prepare_environment)
    )
    assert await _until(started.is_set)
    call.cancel()
    lifespan = app.router.lifespan_context(app)
    await lifespan.__aenter__()
    closing = asyncio.ensure_future(lifespan.__aexit__(None, None, None))
    await asyncio.sleep(0.05)
    assert not closing.done()
    release.set()
    await asyncio.wait_for(closing, timeout=5)

    assert supervisor.events.index("prepared") < supervisor.events.index("supervisor.close")
    for pool in pools:
        with pytest.raises(RuntimeError, match="after shutdown"):
            pool.submit(int)
