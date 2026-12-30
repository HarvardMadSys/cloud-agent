"""Which threads the sandbox manager's requests hold while they wait."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import anyio.to_thread
import pytest
from httpx import ASGITransport, AsyncClient
from tests.support.process_backend import ProcessBackend
from tests.support.sandbox_manager_stand_ins import (
    ArchiveController,
    QuestionlessTurn,
    RunningTerminalProcess,
    SharedSupervisor,
    deliver_archive_policy,
    manager_app,
    session_descriptor,
)
from tests.support.session_requests import forked_child

from cloud_agent_host import sandbox_manager, terminal_session
from cloud_agent_host.cli_events.harness_event import HarnessEvent
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.environment.environment_preparation import EnvironmentPreparation
from cloud_agent_host.manager_api import context, workspaces
from cloud_agent_host.manager_api.terminal_manager import _TerminalManager
from cloud_agent_host.sandbox_manager import create_app
from cloud_agent_host.session_lifecycle import CONFLICT_WAIT_S, SessionLeaseLost
from cloud_agent_host.supervisor.group_archive_policy import ControllerArchivePolicy
from cloud_agent_shared.contract.manager_start import SharedTurnRequest
from cloud_agent_shared.environment import BoundEnvironment, environment_payload
from cloud_agent_shared.environment_snapshots import snapshot_object_key
from cloud_agent_shared.owner_requests import WorkspaceGate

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
    archive = ArchiveController([])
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
            yield HarnessEvent(event_type="message", payload={"text": "hi"}, raw_line="hi")

        @staticmethod
        def wait():
            return SimpleNamespace(
                status="completed",
                final_output="hi",
                exit_code=0,
                native_turn_settled=True,
                prompt_lost=False,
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
    supervisor.stop_in_turn = wait_for_the_cancel  # type: ignore[attr-defined]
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


class _SilentSandboxes:
    """The app over sandboxes that answer nothing until ``answer`` is set."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.answer = threading.Event()
        #: The pool of every thread that has begun to wait for a sandbox.
        self.waits: list[str] = []
        for name in (
            "read_retained_file",
            "read_retained_image",
            "read_retained_bytes",
            "list_retained_images",
            "write_retained_file",
            "apply_ssh_access",
        ):
            monkeypatch.setattr(workspaces, name, self.waits_for({}))
        for name in ("create", "output", "delete", "suspend", "resume"):
            monkeypatch.setattr(_TerminalManager, name, self.waits_for({"state": "exited"}))
        terminal = SimpleNamespace(write=self.waits_for({}), resize=self.waits_for({}))
        monkeypatch.setattr(_TerminalManager, "get_for_control", lambda *_args: terminal)
        supervisor = SharedSupervisor()
        supervisor.workspace_backend.manager.inspect = lambda _name: SimpleNamespace(running=True)
        supervisor.workspace_backend.spec.container_name = "container-shared"
        supervisor.new_sign_in = self.waits_for(None)  # type: ignore[attr-defined]
        supervisor.kept_login = self.waits_for(None)  # type: ignore[attr-defined]
        supervisor.native_memories = self.waits_for([])  # type: ignore[attr-defined]
        supervisor.fork_native = self.waits_for(forked_child())  # type: ignore[attr-defined]
        supervisor.register_manifest = self.waits_for([])  # type: ignore[method-assign]
        self.supervisor = supervisor
        self.app = manager_app(supervisor)

    def waits_for(self, answer: object, *, fails: bool = False):
        def wait(*_args, **_kwargs) -> object:
            self.waits.append(threading.current_thread().name.rpartition("_")[0])
            assert self.answer.wait(60)
            if fails:
                raise SandboxError("docker command timed out")
            return answer

        return wait

    def docker_gives_no_answer(self) -> None:
        """Every step of a turn and every read of a container waits too, and then fails."""
        for name in (
            "acquire",
            "ensure_resident",
            "start_turn",
            "settle",
            "abandon",
            "residency_lost",
            "forget_installation",
            "end_fork",
            "prepare_environment",
            "status",
            "list_for_thread",
            "inventory",
        ):
            setattr(self.supervisor, name, self.waits_for(None, fails=True))


_WORKSPACE, _GROUP = "/workspaces/athr_source", "/shared-sandboxes/athr_source"
_TERMINALS = f"{_WORKSPACE}/terminals"
_LAUNCH = {
    "runtime_id": "claude-code",
    "model": "model",
    "slot_id": 0,
    "inference_base_url": "https://models.example/v1",
    "inference_protocol": "anthropic_messages",
    "inference_source": f"mconn_{'0' * 32}@1",
}
#: An owner's own requests.
_OWNER_REQUESTS = [
    ("GET", f"{_WORKSPACE}/files", None),
    ("GET", f"{_WORKSPACE}/files/image?path=a", None),
    ("GET", f"{_WORKSPACE}/files/bytes?path=a", None),
    ("GET", f"{_WORKSPACE}/artifacts/images", None),
    ("POST", _TERMINALS, {}),
    ("GET", f"{_TERMINALS}/term_a/output", None),
    ("POST", f"{_TERMINALS}/term_a/input", {"data": "YQ=="}),
    ("POST", f"{_TERMINALS}/term_a/resize", {"rows": 24, "cols": 80}),
    ("DELETE", f"{_TERMINALS}/term_a", None),
    ("POST", f"{_GROUP}/new-sign-in", {"runtime_id": "claude-code", "slot_id": 0}),
]
_SAVE = ("PUT", f"{_WORKSPACE}/files?path=a", {"content": "a"})
#: Steps a chat's sandbox takes one at a time.
_ORDERED_STEPS = [
    ("POST", f"{_GROUP}/register", IDENTITY),
    ("POST", f"{_TERMINALS}/suspend", {"job_id": "ajob_source"}),
    ("POST", f"{_TERMINALS}/resume", {"job_id": "ajob_source"}),
    ("PUT", f"{_WORKSPACE}/ssh-access", {"access": {"revision": 1}}),
]
#: Steps of a chat's one turn, and a fork, for which its sandbox has a few places.
_OTHER_STEPS = [
    ("POST", f"{_GROUP}/kept-login", {"token": "lease"}),
    ("POST", f"{_GROUP}/native-memories", {"token": "lease"}),
    (
        "POST",
        f"{_GROUP}/fork",
        {
            **IDENTITY,
            "operation_id": "fork-one",
            "source_native_session_id": "native-source",
            "source_native_turn_no": 1,
            "target_thread_id": "athr_new",
            "target_slot_id": 1,
            "source_launch": _LAUNCH,
            "target_launch": {**_LAUNCH, "slot_id": 1},
        },
    ),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("request_", "sent", "at_once", "pool"),
    [
        *((request, 9, 8, "owner-request") for request in _OWNER_REQUESTS),
        (_SAVE, 9, 1, "owner-request"),
        *((request, 3, 1, "environment-preparation") for request in _ORDERED_STEPS),
        *((request, 3, 3, "environment-preparation") for request in _OTHER_STEPS),
    ],
    ids=lambda value: " ".join(value[:2]) if isinstance(value, tuple) else str(value),
)
async def test_waiting_for_a_sandbox_holds_no_thread_of_the_default_executor(
    monkeypatch: pytest.MonkeyPatch,
    request_: tuple[str, str, object],
    sent: int,
    at_once: int,
    pool: str,
):
    """One chat's requests hold a few threads of another pool, and the rest wait without one."""
    default_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="loop-default")
    asyncio.get_running_loop().set_default_executor(default_executor)
    sandboxes = _SilentSandboxes(monkeypatch)
    method, path, body = request_
    async with AsyncClient(
        transport=ASGITransport(app=sandboxes.app), base_url="http://sandbox_manager"
    ) as client:
        calls = [
            asyncio.ensure_future(client.request(method, path, headers=AUTH, json=body))
            for _ in range(sent)
        ]
        try:
            assert await _until(lambda: len(sandboxes.waits) == at_once)
            health = await asyncio.wait_for(client.get("/health", headers=AUTH), timeout=10)
            assert health.status_code == 200
            assert len(sandboxes.waits) == at_once
            assert not any(call.done() for call in calls)
        finally:
            sandboxes.answer.set()
            answers = await asyncio.gather(*calls, return_exceptions=True)
            default_executor.shutdown(wait=False)

    assert [getattr(answer, "status_code", answer) for answer in answers] == [200] * sent
    assert set(sandboxes.waits) == {pool}


@pytest.mark.asyncio
async def test_saves_that_wait_for_another_hold_up_no_read_and_are_refused_in_time(
    monkeypatch: pytest.MonkeyPatch,
):
    """The page has given up by then, so none of them may run once the first one ends."""
    sandboxes = _SilentSandboxes(monkeypatch)
    monkeypatch.setattr(context, "SAVE_WAIT_S", 0.5)
    monkeypatch.setattr(workspaces, "read_retained_file", lambda *_a, **_k: {"kind": "file"})
    method, path, body = _SAVE
    async with AsyncClient(
        transport=ASGITransport(app=sandboxes.app), base_url="http://sandbox_manager"
    ) as client:
        first, *others = (
            asyncio.ensure_future(client.request(method, path, headers=AUTH, json=body))
            for _ in range(10)
        )
        try:
            assert await _until(lambda: sandboxes.waits)
            read = await asyncio.wait_for(client.get(path, headers=AUTH), timeout=10)
            refused = await asyncio.wait_for(asyncio.gather(*others), timeout=20)
        finally:
            sandboxes.answer.set()
            saved = await first

    assert (read.status_code, saved.status_code) == (200, 200)
    assert {answer.status_code for answer in refused} == {503}
    assert "was not saved" in refused[0].json()["detail"]
    assert len(sandboxes.waits) == 1


#: A turn's own steps, and the reads of all a host holds.
_CONTAINER_STEPS = [
    ("POST", f"{_GROUP}/acquire", {**IDENTITY, "owner": "attempt:1", "activation_generation": 4}),
    ("POST", f"{_GROUP}/resident", {"token": "lease", "launch": _LAUNCH}),
    ("POST", f"{_GROUP}/turn", {"token": "lease", "prompt": "work", "model": "model"}),
    ("POST", f"{_GROUP}/settle", {"token": "lease", "job_id": "ajob_a", "context_status": "live"}),
    ("POST", f"{_GROUP}/abandon", {"token": "lease"}),
    ("POST", f"{_GROUP}/residency-lost", {"generation": 7}),
    ("POST", f"{_GROUP}/forget-installation", {"token": "lease"}),
    ("POST", f"{_GROUP}/fork/end", {"operation_id": "fork-one", "target_thread_id": "athr_new"}),
    ("GET", "/sandboxes", None),
]
_ENVIRONMENT = environment_payload(
    BoundEnvironment(binding_id="bound", setup_script="./install", start_script="./serve")
)
#: What a page or the control plane asks again while its last question is still open.
_REPEATED_READS = [
    ("GET", _GROUP, None),
    ("GET", "/sandboxes?thread_id=athr_source", None),
    ("GET", _TERMINALS, None),
    ("GET", f"{_TERMINALS}/term_a/stream", None),
    ("GET", f"{_TERMINALS}/term_a/output", None),
    ("DELETE", f"{_TERMINALS}/term_a", None),
    ("POST", f"{_TERMINALS}/suspend", {"job_id": "ajob_source"}),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("request_", "at_once", "pool"),
    [
        *((request, 5, "container-step") for request in _CONTAINER_STEPS),
        *((request, 1, "container-step") for request in _REPEATED_READS),
        (("GET", f"{_WORKSPACE}/environment/status?binding_id=bound", None), 1, "container-step"),
        (("POST", _TERMINALS, {"environment": _ENVIRONMENT}), 1, "environment-preparation"),
    ],
    ids=lambda value: " ".join(value[:2]) if isinstance(value, tuple) else str(value),
)
async def test_a_container_docker_gives_no_answer_for_leaves_stop_and_the_health_check(
    monkeypatch: pytest.MonkeyPatch,
    request_: tuple[str, str, object],
    at_once: int,
    pool: str,
):
    """Docker takes half a minute to give up on it. A repeated read joins the one that waits."""
    default_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="loop-default")
    asyncio.get_running_loop().set_default_executor(default_executor)
    sandboxes = _SilentSandboxes(monkeypatch)
    sandboxes.docker_gives_no_answer()
    monkeypatch.setattr(EnvironmentPreparation, "status", sandboxes.waits_for(None, fails=True))
    sandboxes.supervisor.stop_turn = lambda *_args, **_kwargs: True  # type: ignore[attr-defined]
    method, path, body = request_
    async with AsyncClient(
        transport=ASGITransport(app=sandboxes.app, raise_app_exceptions=False),
        base_url="http://sandbox_manager",
    ) as client:
        calls = [
            asyncio.ensure_future(client.request(method, path, headers=AUTH, json=body))
            for _ in range(5)
        ]
        try:
            assert await _until(lambda: len(sandboxes.waits) == at_once)
            stop = client.post(f"{_GROUP}/stop-turn", headers=AUTH, json={"owner": "attempt:1"})
            assert (await asyncio.wait_for(stop, timeout=10)).json() == {"interrupted": True}
            health = await asyncio.wait_for(client.get("/health", headers=AUTH), timeout=10)
            assert health.status_code == 200
            assert len(sandboxes.waits) == at_once
            assert not any(call.done() for call in calls)
        finally:
            sandboxes.answer.set()
            answers = await asyncio.gather(*calls)
            default_executor.shutdown(wait=False)

    assert len({(answer.status_code, answer.text) for answer in answers}) == 1
    assert set(sandboxes.waits) == {pool}


@pytest.mark.asyncio
async def test_with_every_container_step_waiting_stop_and_the_health_check_are_answered(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(sandbox_manager, "MAX_CONTAINER_STEPS", 2)
    sandboxes = _SilentSandboxes(monkeypatch)
    sandboxes.docker_gives_no_answer()
    sandboxes.supervisor.stop_turn = lambda *_args, **_kwargs: True  # type: ignore[attr-defined]
    async with AsyncClient(
        transport=ASGITransport(app=sandboxes.app), base_url="http://sandbox_manager"
    ) as client:
        reads = [asyncio.ensure_future(client.get("/sandboxes", headers=AUTH)) for _ in range(6)]
        try:
            assert await _until(lambda: len(sandboxes.waits) == 2)
            stop = client.post(f"{_GROUP}/stop-turn", headers=AUTH, json={"owner": "attempt:1"})
            assert (await asyncio.wait_for(stop, timeout=10)).json() == {"interrupted": True}
            health = await asyncio.wait_for(client.get("/health", headers=AUTH), timeout=10)
            assert health.status_code == 200
            assert len(sandboxes.waits) == 2
        finally:
            sandboxes.answer.set()
            await asyncio.gather(*reads)


@pytest.mark.asyncio
@pytest.mark.parametrize("path", [_GROUP, "/sandboxes?thread_id=athr_source", _TERMINALS])
async def test_whoever_joined_a_read_that_a_start_superseded_asks_once_more(
    monkeypatch: pytest.MonkeyPatch, path: str
):
    """The one who asked first gets the failure, as before."""
    sandboxes = _SilentSandboxes(monkeypatch)
    started = threading.Event()
    reads: list[None] = []

    def read(answer):
        def superseded_at_first(*_args):
            reads.append(None)
            if len(reads) == 1:
                assert started.wait(60)
                raise SessionLeaseLost("shared sandbox lifecycle changed during observation")
            return answer

        return superseded_at_first

    descriptor = session_descriptor("athr_source")
    monkeypatch.setattr(sandboxes.supervisor, "status", read(descriptor), raising=False)
    monkeypatch.setattr(sandboxes.supervisor, "list_for_thread", read([descriptor]), raising=False)
    async with AsyncClient(
        transport=ASGITransport(app=sandboxes.app), base_url="http://sandbox_manager"
    ) as client:
        first = asyncio.ensure_future(client.get(path, headers=AUTH))
        assert await _until(lambda: reads)
        joined = [asyncio.ensure_future(client.get(path, headers=AUTH)) for _ in range(3)]
        await asyncio.sleep(0.1)
        assert len(reads) == 1
        started.set()
        answers = [answer.status_code for answer in await asyncio.gather(first, *joined)]

    assert answers == [409, 200, 200, 200]
    assert len(reads) == 2, "those who joined share the second read too"


@pytest.mark.asyncio
async def test_a_policy_sent_again_waits_for_the_start_the_first_one_began():
    """The first start reads every container, and the runner repeats a policy left unanswered."""
    default_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="loop-default")
    asyncio.get_running_loop().set_default_executor(default_executor)
    archive = ArchiveController([])
    supervisor = SharedSupervisor(archive_policy=ControllerArchivePolicy(archive))  # type: ignore[arg-type]
    read = threading.Event()
    starts: list[str] = []

    def start() -> None:
        starts.append(threading.current_thread().name.rpartition("_")[0])
        assert read.wait(60)

    supervisor.start = start  # type: ignore[method-assign]
    app = create_app(
        backend=ProcessBackend(acknowledged_unsafe=True),
        token=TOKEN,
        shared_session_supervisor=supervisor,  # type: ignore[arg-type]
        sandbox_archive_controller=archive,  # type: ignore[arg-type]
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://sandbox_manager"
    ) as client:
        policies = [asyncio.ensure_future(deliver_archive_policy(client, TOKEN)) for _ in range(5)]
        try:
            assert await _until(lambda: starts)
            health = await asyncio.wait_for(client.get("/health", headers=AUTH), timeout=10)
            assert health.json()["sandbox_archives"]["supervisor_ready"] is False
        finally:
            read.set()
            await asyncio.gather(*policies)
            default_executor.shutdown(wait=False)

    assert starts == ["container-step"]


@pytest.mark.asyncio
async def test_a_chat_at_its_limit_holds_up_no_other_chat_and_none_of_its_own_turns(
    monkeypatch: pytest.MonkeyPatch,
):
    """With as many file reads open as a chat may have, all that must not wait for them runs."""
    sandboxes = _SilentSandboxes(monkeypatch)
    async with AsyncClient(
        transport=ASGITransport(app=sandboxes.app), base_url="http://sandbox_manager"
    ) as client:

        def send(method: str, path: str, body: object = None) -> asyncio.Future:
            return asyncio.ensure_future(client.request(method, path, headers=AUTH, json=body))

        reads = [send("GET", f"{_WORKSPACE}/files") for _ in range(9)]
        others: list[asyncio.Future] = []
        try:
            assert await _until(lambda: len(sandboxes.waits) == 8)
            others += [
                send("GET", "/workspaces/athr_child/files"),
                send("DELETE", f"{_TERMINALS}/term_a"),
                send("POST", f"{_TERMINALS}/suspend", {"job_id": "ajob_source"}),
                send("PUT", f"{_WORKSPACE}/ssh-access", {"access": {"revision": 1}}),
                send("POST", f"{_GROUP}/register", IDENTITY),
            ]
            assert await _until(lambda: len(sandboxes.waits) == 8 + len(others))
        finally:
            sandboxes.answer.set()
            answers = await asyncio.gather(*reads, *others, return_exceptions=True)

    assert {getattr(answer, "status_code", answer) for answer in answers} == {200}


@pytest.mark.asyncio
async def test_a_registrations_time_runs_while_it_waits_for_the_one_before():
    """Else each further one would wait for a stopping group half a minute longer."""
    supervisor = SharedSupervisor()
    first_may_end = threading.Event()
    limits: list[float] = []

    def register_manifest(*_args, wait_until: float, **_kwargs) -> list[object]:
        limits.append(wait_until)
        assert first_may_end.wait(60)
        return []

    supervisor.register_manifest = register_manifest  # type: ignore[method-assign]
    async with AsyncClient(
        transport=ASGITransport(app=manager_app(supervisor)), base_url="http://sandbox_manager"
    ) as client:
        calls = [
            asyncio.ensure_future(client.post(f"{_GROUP}/register", headers=AUTH, json=IDENTITY))
            for _ in range(2)
        ]
        try:
            assert await _until(lambda: limits)
            assert (await client.get("/health", headers=AUTH)).status_code == 200
        finally:
            first_ended = time.monotonic()
            first_may_end.set()
            answers = await asyncio.gather(*calls)

    assert [answer.status_code for answer in answers] == [200, 200]
    assert limits[1] < first_ended + CONFLICT_WAIT_S


@pytest.mark.asyncio
async def test_a_gate_forgets_a_workspace_once_nobody_holds_or_waits_for_a_place():
    """A sandbox manager serves many workspaces in its time; a cancelled wait counts as gone."""
    gate = WorkspaceGate(1)

    async def visit() -> None:
        async with gate.enter("athr_source"):
            pass

    async with gate.enter("athr_source"):
        waiting = asyncio.create_task(visit())
        await asyncio.sleep(0)
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        assert list(gate._open) == ["athr_source"]
    assert gate._open == {}


def test_a_close_gives_its_thread_back_while_another_waits_for_the_terminals_programs(monkeypatch):
    """The second one fails as any close that could not be confirmed, and can be retried."""
    monkeypatch.setattr(terminal_session, "CLOSE_WAIT_S", 0.05)
    killing, ended = threading.Event(), threading.Event()

    class SlowToEnd(RunningTerminalProcess):
        def kill(self) -> None:
            killing.set()
            assert ended.wait(60)
            super().kill()

    session = terminal_session._TerminalSession(
        terminal_id="term_a", process=SlowToEnd(), rows=24, cols=80, now=time.monotonic()
    )
    session.start()
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(session.close)
        try:
            assert killing.wait(10)
            with pytest.raises(SandboxError, match="already being closed"):
                pool.submit(session.close).result(timeout=10)
        finally:
            ended.set()
        assert first.result(timeout=10)["state"] == "closed"
    assert session.close()["state"] == "closed"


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
    pools += [context.preparation_pool, context.stop_pool, context.owner_pool]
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
