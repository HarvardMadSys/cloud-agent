"""Which ids the host's lines get: the sandbox manager's, over real HTTP, and a turn's process's."""

from __future__ import annotations

import contextlib
import json
import logging
import queue
import threading
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from tests.support.model_urls import connection_url
from tests.support.sandbox_manager_stand_ins import (
    RunningTerminalProcess,
    SharedSupervisor,
    manager_app,
)
from tests.support.served_logs import ask, ids_in, ids_of, process_logs, serving
from tests.support.services import use_services
from tests.unit.test_claude_turn_settlement import _INIT, _RESULT, _read, _ResidentProcess, _say
from tests.unit.test_member_launch_census import _context as _launch_context

from cloud_agent import app as control_plane
from cloud_agent.api.services import ApiServices
from cloud_agent.relays.model.services import ModelRelayServices
from cloud_agent.sandbox_manager.sandbox_commands import open_terminal
from cloud_agent.sandbox_manager.sandbox_manager_client import (
    SandboxManagerClient as ControlPlaneClient,
)
from cloud_agent.workers.process_services import GitHubRelayServices, ListenerServices
from cloud_agent_host import archive_relay, sandbox_manager
from cloud_agent_host.drivers import LaunchContext, TurnInput
from cloud_agent_host.logging_utils import configure_process_logging
from cloud_agent_host.observe.guest_observer import GuestObservation
from cloud_agent_host.observe.turn_recorder import SharedTurnTelemetry
from cloud_agent_host.runtimes import ClaudeCodeRuntime
from cloud_agent_host.runtimes.live import driver_for
from cloud_agent_host.sandbox_manager_client import SandboxManagerClient, SandboxManagerError
from cloud_agent_shared.contract.call import NoFields
from cloud_agent_shared.contract.manager_terminals import (
    CLOSE_TERMINAL,
    FOLLOW_TERMINAL,
    LIST_TERMINALS,
    TerminalFollowRequest,
)
from cloud_agent_shared.log_context import LOG_CONTEXT_HEADER, LogIds, bind

if TYPE_CHECKING:
    import io
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from fastapi import FastAPI

_TOKEN = "sandbox-manager-secret"
_WAIT_S = 10.0
logger = logging.getLogger("test_log_context_host")


def _chat(thread_id: str) -> LogIds:
    return LogIds(thread_id=thread_id, sandbox_id=thread_id.replace("athr", "asbx"))


def _turn(thread_id: str, number: int) -> LogIds:
    return LogIds(job_id=f"ajob_{number}", attempt_id=number, **_chat(thread_id))


class _LoggingProcess(_ResidentProcess):
    """A resident agent process whose output is logged as it is read."""

    def lines(self) -> Iterator[str]:
        for line in super().lines():
            logger.info("read a line of the process")
            yield line


class _Chats(SharedSupervisor):
    """A resident agent for each conversation. Every step of a turn logs one line."""

    def __init__(self, state_dir: Path, *thread_ids: str, turns_at_once: int) -> None:
        super().__init__()
        self.threads.update(thread_ids)
        self.processes = {thread_id: _LoggingProcess() for thread_id in thread_ids}
        self._sessions = {
            thread_id: driver_for(ClaudeCodeRuntime()).launch_live(
                LaunchContext(
                    workdir="/w",
                    model_base_url=connection_url("claude-code"),
                    credential="agr",
                    state_dir=str(state_dir),
                    spawn_live=lambda _argv, _env, process=process: process,
                    log_ids=_chat(thread_id),
                )
            )
            for thread_id, process in self.processes.items()
        }
        self._together = threading.Barrier(turns_at_once)

    def start_turn(self, thread_id: str, _token: str, **asked: Any) -> Any:
        session, prompt = self._sessions[thread_id], asked["prompt"]
        turn = session.start_turn(TurnInput(prompt, asked["model"], None, asked["prompt_lead"]))
        # The first turn that waits only so long for a line starts the thread that reads them.
        with contextlib.suppress(queue.Empty):
            session.next_line(0)  # type: ignore[attr-defined]
        self.processes[thread_id].emit(_INIT, _read(prompt), _say("Done."), _RESULT)
        lines = turn.lines

        def logged() -> Iterator[Any]:
            for event in lines():
                logger.info("read an event of the turn")
                yield event

        turn.lines = logged  # type: ignore[method-assign]
        self._together.wait(_WAIT_S)
        logger.info("started a turn")
        return turn

    def complete_turn(self, *_turn: object) -> SharedTurnTelemetry:
        self._together.wait(_WAIT_S)
        logger.info("completed a turn")
        return SharedTurnTelemetry(observation=GuestObservation.unavailable("not a Kata guest"))

    def close_sessions(self) -> None:
        for session in self._sessions.values():
            session.close()


def _take_turns(client: SandboxManagerClient, *turns: LogIds) -> None:
    """Run ``turns`` at once, as as many processes would."""
    failures: list[BaseException] = []

    def take(ids: LogIds) -> None:
        thread_id = str(ids["thread_id"])
        try:
            with bind(**ids):
                stream = client.start_shared_turn(
                    thread_id,
                    token="lease",
                    prompt=f"the prompt of {ids['job_id']}",
                    model="a-model",
                    reasoning_effort=None,
                    read_timeout_s=_WAIT_S,
                )
                assert [frame["kind"] for frame in stream.frames()][-1] == "result"
        except BaseException as exc:
            failures.append(exc)

    threads = [threading.Thread(target=take, args=(ids,)) for ids in turns]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert failures == []


def _lines(written: io.StringIO, message: str) -> list[dict[str, Any]]:
    """The ids of each line whose message contains ``message``."""
    return [
        ids_in(line)
        for line in map(json.loads, written.getvalue().splitlines())
        if message in line["message"]
    ]


def test_turns_at_once_and_one_after_another_keep_their_own_ids(monkeypatch, tmp_path) -> None:
    """The second turn of a conversation uses the agent process that the first one started."""
    monkeypatch.setenv("AGENT_LOG_FORMAT", "json")
    chats = _Chats(tmp_path, "athr_1", "athr_2", turns_at_once=2)
    rounds = [[_turn("athr_1", 1), _turn("athr_2", 2)], [_turn("athr_1", 3), _turn("athr_2", 4)]]
    with process_logs(monkeypatch) as written:
        configure_process_logging()
        with serving(lambda: manager_app(chats), log_config=None) as (host, port):
            client = SandboxManagerClient(f"http://{host}:{port}", _TOKEN, timeout=_WAIT_S)
            for turns in rounds:
                _take_turns(client, *turns)
            client.close()
        chats.close_sessions()

    turns = [dict(ids) for turns in rounds for ids in turns]
    for message in ("started a turn", "completed a turn", "/turn HTTP"):
        lines = _lines(written, message)
        assert sorted(lines, key=lambda ids: ids["job_id"]) == turns, message
    events = _lines(written, "read an event of the turn")
    assert len(events) > len(turns)
    assert all(ids in turns for ids in events)
    assert {ids["job_id"] for ids in events} == {ids["job_id"] for ids in turns}
    # The thread that reads the process outlives the turn that started it.
    output = _lines(written, "read a line of the process")
    assert len(output) == 16
    assert all(ids in (_chat("athr_1"), _chat("athr_2")) for ids in output)


@pytest.mark.parametrize("log_format", ["json", "text"])
def test_an_unhandled_error_of_the_sandbox_manager_names_the_turn(
    monkeypatch, log_format: str
) -> None:
    """In the format of the process, whose server is started as its own ``main`` starts it."""
    monkeypatch.setenv("AGENT_LOG_FORMAT", log_format)

    class Broken(SharedSupervisor):
        def interrupt(self, _thread_id: str, _token: str) -> None:
            raise RuntimeError("a bug")

    def run(app: FastAPI, **config: Any) -> None:
        with (
            serving(lambda: app, **config) as (host, port),
            bind(job_id="ajob_1", attempt_id=3, sandbox_id="asbx_1"),
        ):
            client = SandboxManagerClient(f"http://{host}:{port}", _TOKEN, timeout=_WAIT_S)
            with pytest.raises(SandboxManagerError):
                client.interrupt_shared("athr_source", token="lease")
            client.close()

    monkeypatch.setattr(sandbox_manager, "create_app", lambda: manager_app(Broken()))
    monkeypatch.setattr(sandbox_manager.uvicorn, "run", run)
    with process_logs(monkeypatch) as written:
        assert sandbox_manager.main([]) == 0
    named = {
        "job_id": "ajob_1",
        "attempt_id": 3,
        "thread_id": "athr_source",
        "sandbox_id": "asbx_1",
    }
    if log_format == "json":
        assert ids_of(written, "Exception in ASGI application") == [named]
        return
    [line] = [line for line in written.getvalue().splitlines() if "Exception in ASGI" in line]
    assert " - uvicorn.error - ERROR - " in line
    for name, value in named.items():
        assert f" {name}={value}" in line


_FORGED = "job_id=ajob_forged;attempt_id=9;thread_id=athr_forged;sandbox_id=asbx_forged"


def _listener(create: Callable[[], FastAPI], kind: type[ListenerServices]) -> FastAPI:
    """One of the control plane's listeners, with the services that its start would give it."""
    app = create()
    use_services(app, kind)
    return app


@pytest.mark.parametrize(
    ("create", "token"),
    [
        (lambda: manager_app(SharedSupervisor()), None),
        (lambda: manager_app(SharedSupervisor()), "another-secret"),
        (lambda: _listener(control_plane.create_app, ApiServices), _TOKEN),
        (lambda: _listener(control_plane.create_mcp_app, ListenerServices), _TOKEN),
        (lambda: _listener(control_plane.create_github_relay_app, GitHubRelayServices), _TOKEN),
        (lambda: _listener(control_plane.create_model_relay_app, ModelRelayServices), _TOKEN),
        (
            lambda: archive_relay.create_app(control_plane_url="http://api", manager_token=_TOKEN),
            _TOKEN,
        ),
    ],
    ids=[
        "sandbox-manager-without-a-token",
        "sandbox-manager-with-a-wrong-token",
        "api",
        "mcp-relay",
        "github-relay",
        "model-relay",
        "archive-relay",
    ],
)
def test_a_forged_header_changes_no_line(
    monkeypatch, create: Callable[[], FastAPI], token: str | None
) -> None:
    monkeypatch.setenv("AGENT_LOG_FORMAT", "json")
    headers = {LOG_CONTEXT_HEADER: _FORGED}
    if token is not None:
        headers["X-Agent-Workspace-Token"] = token
    paths = ("/shared-sandboxes/athr_source", "/v1/agent/jobs/ajob_1", "/v1/agent/mcp")
    with process_logs(monkeypatch) as written:
        configure_process_logging()
        answers = ask(create, *paths, headers=headers, log_config=None, lifespan="off")
    assert len(answers) == 3
    assert all(status >= 400 for status in answers)
    lines = [json.loads(line) for line in written.getvalue().splitlines()]
    assert sum(" HTTP/1.1" in line["message"] for line in lines) == 3
    # A listener's own line may say that it knows no id.
    assert [any(ids_in(line).values()) for line in lines] == [False] * len(lines)


@pytest.mark.parametrize(
    ("headers", "ids"),
    [
        ([(LOG_CONTEXT_HEADER, "job_id=ajob_1;thread_id=athr_child")], {"job_id": "ajob_1"}),
        # The path's conversation is another one, so the header names other work.
        ([(LOG_CONTEXT_HEADER, "job_id=ajob_1;thread_id=athr_other")], {}),
        ([(LOG_CONTEXT_HEADER, "job_id=ajob_1;job_id=ajob_1")], {}),
        ([(LOG_CONTEXT_HEADER, "job_id=ajob_1"), (LOG_CONTEXT_HEADER, "attempt_id=3")], {}),
        ([], {}),
    ],
)
def test_a_request_gets_the_ids_of_its_header_and_the_conversation_of_its_path(
    monkeypatch, headers: list[tuple[str, str]], ids: dict[str, Any]
) -> None:
    monkeypatch.setenv("AGENT_LOG_FORMAT", "json")
    with process_logs(monkeypatch) as written:
        configure_process_logging()
        with serving(lambda: manager_app(SharedSupervisor()), log_config=None) as (host, port):
            address = f"http://{host}:{port}"
            token = ("X-Agent-Workspace-Token", _TOKEN)
            for path in ("/shared-sandboxes/athr_child", "/workspaces/athr_child/terminals"):
                answer = httpx.get(address + path, headers=[token, *headers])
                assert answer.status_code == 200, answer.text
    expected = {**ids, "thread_id": "athr_child"}
    assert _lines(written, "GET /") == [expected, expected]


async def test_a_terminal_names_the_conversation_that_opened_it(monkeypatch) -> None:
    """Its sandbox began with another one, and it outlives the turn that asked for it."""
    monkeypatch.setenv("AGENT_LOG_FORMAT", "json")
    chunks = RunningTerminalProcess.chunks

    def logged(process: RunningTerminalProcess) -> Iterator[bytes]:
        logger.info("read a terminal")
        yield from chunks(process)

    monkeypatch.setattr(RunningTerminalProcess, "chunks", logged)
    with process_logs(monkeypatch) as written:
        configure_process_logging()
        with serving(lambda: manager_app(SharedSupervisor()), log_config=None) as (host, port):
            client = ControlPlaneClient(f"http://{host}:{port}", _TOKEN)
            with bind(job_id="ajob_1", attempt_id=3, thread_id="athr_child"):
                opened = await open_terminal(client, "athr_child", rows=24, cols=80)
            await client.send(
                CLOSE_TERMINAL, NoFields(), workspace_id="athr_child", terminal_id=opened["id"]
            )
    assert _lines(written, "read a terminal") == [
        {"thread_id": "athr_child", "sandbox_id": "asbx_shared"}
    ]


def test_an_agents_process_starts_with_its_conversation_and_sandbox() -> None:
    context, _process = _launch_context([])
    assert context.log_ids == {"thread_id": "athr_meter", "sandbox_id": "asbx_meter"}


async def test_the_control_planes_client_names_the_work_of_each_request(monkeypatch) -> None:
    """Its streams too, which have a client of their own."""
    monkeypatch.setenv("AGENT_LOG_FORMAT", "json")
    with process_logs(monkeypatch) as written:
        configure_process_logging()
        with serving(lambda: manager_app(SharedSupervisor()), log_config=None) as (host, port):
            client = ControlPlaneClient(f"http://{host}:{port}", _TOKEN)
            with bind(job_id="ajob_1", thread_id="athr_source"):
                await client.send(LIST_TERMINALS, NoFields(), workspace_id="athr_source")
            await client.send(LIST_TERMINALS, NoFields(), workspace_id="athr_child")
            with (
                bind(job_id="ajob_2", thread_id="athr_source"),
                pytest.raises(Exception, match="terminal"),
            ):
                await client.open_stream(
                    FOLLOW_TERMINAL,
                    TerminalFollowRequest(),
                    workspace_id="athr_source",
                    terminal_id="term_gone",
                )
    assert _lines(written, "GET /") == [
        {"job_id": "ajob_1", "thread_id": "athr_source"},
        {"thread_id": "athr_child"},
        {"job_id": "ajob_2", "thread_id": "athr_source"},
    ]
