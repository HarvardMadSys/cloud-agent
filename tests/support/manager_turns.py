"""A turn of a member whose agent does what a test says, and the bytes that its stream brings."""

from __future__ import annotations

import contextlib
import queue
import threading
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, NamedTuple
from unittest import mock

import httpx
from tests.support.manager_members import MemberSupervisor
from tests.support.manager_wire import TOKEN
from tests.support.sandbox_manager_stand_ins import QuestionlessTurn, manager_app
from tests.support.stand_in_manager import address, serving

from cloud_agent_host import sandbox_manager_client
from cloud_agent_host.cli_events.harness_event import HarnessEvent
from cloud_agent_host.drivers import InputOutcome, TurnResult
from cloud_agent_host.sandbox_manager_client import SandboxManagerClient
from cloud_agent_host.turn import turn_stream
from cloud_agent_shared.secret_redaction import SecretRedactor

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

    import uvicorn

#: When every event of a turn here happened, and what its report says of the resources it used.
READ_AT = "2026-12-29T01:02:03.000004+00:00"
RESOURCES = {"process_observation_complete": True, "tool_calls": []}
_S = 30.0
#: How long a turn may run, and how long its runner then waits for each line.
TURN_S = 1800.0
LINE_S = TURN_S + 180.0 + 0.5


class FixedRecorder:
    """The recorder of a turn, whose every reading is the same."""

    def __init__(self, _thread_id: str) -> None:
        pass

    def observe(self, _event: HarnessEvent) -> str:
        return READ_AT

    def now(self) -> str:
        return READ_AT

    def report(self, telemetry: object) -> dict[str, Any]:
        return {**RESOURCES, "closed": telemetry is not None}


class StagedTurn(QuestionlessTurn):
    """A turn whose agent prints each event that a test makes it ``say``, until its ``end``."""

    def __init__(self) -> None:
        self.saved_session_id: str | None = None
        self.result = TurnResult("completed", "done", 0, native_turn_settled=True)
        self.late: list[object] = []
        self.question_changes = 0
        self._silence = threading.Event()
        self._said: queue.Queue[HarnessEvent | Exception | None] = queue.Queue()

    def say(self, *events: HarnessEvent | Exception) -> None:
        for event in events:
            self._said.put(event)

    def end(self) -> None:
        self._said.put(None)

    def fall_silent(self) -> None:
        """Wait until the manager has waited twice for an event, 0.25 s each time, and got none.

        What it does after the first of the two has then been done.
        """
        for _ in range(2):
            self._silence.clear()
            assert self._silence.wait(_S)

    def overdue_events(self, _caught_up: object) -> list[object]:
        # The manager asks each time that it has waited for an event in vain.
        self._silence.set()
        return []

    def interrupt(self) -> None:
        self.result = TurnResult("cancelled", "", 130, native_turn_settled=True)
        self.end()

    def lines(self) -> Iterator[HarnessEvent]:
        while (said := self._said.get(timeout=_S)) is not None:
            if isinstance(said, Exception):
                raise said
            yield said

    def wait(self) -> TurnResult:
        return self.result

    def stderr_text(self) -> str:
        return "a warning\n"

    def metered_events(self) -> list[object]:
        return self.late

    def take_question_change(self) -> bool:
        changed, self.question_changes = self.question_changes > 0, 0
        return changed


class TurnSupervisor(MemberSupervisor):
    """A supervisor that starts its one ``turn``, until it is given a ``failure``."""

    def __init__(self, **stand_ins: Any) -> None:
        super().__init__(**stand_ins)
        self.turn = StagedTurn()
        self.boundary_failure: Exception | None = None
        self.checkpoints: list[dict[str, Any]] = []
        self.aborted = threading.Event()

    def start_turn(self, thread_id: str, token: str, **asked: Any) -> StagedTurn:
        self._step("start_turn", thread_id, token, asked)
        return self.turn

    def complete_turn(self, thread_id: str, token: str, _turn: object) -> object:
        self.calls.append(("complete_turn", thread_id, token))
        if self.boundary_failure is not None:
            raise self.boundary_failure
        return object()

    def abort_turn(self, thread_id: str, token: str, turn: StagedTurn) -> object:
        self.calls.append(("abort_turn", thread_id, token))
        turn.end()
        self.aborted.set()
        return object()

    def interrupt(self, thread_id: str, token: str) -> None:
        super().interrupt(thread_id, token)
        self.turn.interrupt()

    def stop_turn(self, thread_id: str, *, owner: str) -> bool:
        self.calls.append(("stop_turn", thread_id, owner))
        self.turn.interrupt()
        return True

    def inject_input(
        self, thread_id: str, *, owner: str, message_id: str, text: str
    ) -> InputOutcome:
        self.calls.append(("inject_input", thread_id, owner, message_id))
        self.turn.say(HarnessEvent("user_message", {"id": message_id, "text": text}))
        return InputOutcome(True)

    def take_reported_checkpoint(self, _thread_id: str, _turn: object) -> dict[str, Any] | None:
        return self.checkpoints.pop(0) if self.checkpoints else None


@dataclass
class StreamedExchange:
    """One request as the client sent it, and as much of the answer as it has read."""

    method: str
    path: str
    body: bytes
    sent_as: str | None
    #: How long the client waits for each part of the exchange.
    timeouts: dict[str, float]
    status: int
    #: The answer's headers besides its length and what the server says of itself.
    answered_as: dict[str, str]
    answer: bytearray = field(default_factory=bytearray)


class _Kept(httpx.SyncByteStream):
    """A stream whose bytes are kept as they are read."""

    def __init__(self, stream: httpx.SyncByteStream, kept: bytearray) -> None:
        self._stream = stream
        self._kept = kept

    def __iter__(self) -> Iterator[bytes]:
        for chunk in self._stream:
            self._kept.extend(chunk)
            yield chunk

    def close(self) -> None:
        self._stream.close()


class _Recording(httpx.BaseTransport):
    def __init__(self, exchanges: list[StreamedExchange]) -> None:
        self._exchanges = exchanges
        self._http = httpx.HTTPTransport()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        response = self._http.handle_request(request)
        exchange = StreamedExchange(
            method=request.method,
            path=request.url.raw_path.decode(),
            body=request.content,
            sent_as=request.headers.get("content-type"),
            timeouts=request.extensions["timeout"],
            status=response.status_code,
            answered_as={
                name: value
                for name, value in response.headers.items()
                if name not in {"content-length", "date", "server"}
            },
        )
        self._exchanges.append(exchange)
        assert isinstance(response.stream, httpx.SyncByteStream)
        response.stream = _Kept(response.stream, exchange.answer)
        return response

    def close(self) -> None:
        self._http.close()


class TurnWire:
    """The runner's client and the real app of a ``supervisor``, with HTTP on a port between them."""

    def __init__(self, supervisor: TurnSupervisor, server: uvicorn.Server) -> None:
        self.supervisor = supervisor
        self.address = address(server)
        self.exchanges: list[StreamedExchange] = []
        self._server = server
        build = sandbox_manager_client.SharedClient
        with mock.patch.object(
            sandbox_manager_client,
            "SharedClient",
            lambda **kwargs: build(transport=_Recording(self.exchanges), **kwargs),
        ):
            self.client = SandboxManagerClient(self.address, TOKEN, timeout=180.0)

    def cut(self) -> None:
        """Break every connection, as a manager that is killed does."""
        for connection in list(self._server.server_state.connections):
            loop = connection.loop  # type: ignore[union-attr]
            loop.call_soon_threadsafe(connection.transport.abort)  # type: ignore[union-attr]


@contextlib.contextmanager
def turn_wire(supervisor: TurnSupervisor) -> Iterator[TurnWire]:
    """A :class:`TurnWire` for as long as the block runs."""
    with serving(manager_app(supervisor)) as server:
        wire = TurnWire(supervisor, server)
        try:
            yield wire
        finally:
            # A stream that a failed test left open would hold the server.
            supervisor.turn.end()
            wire.client.close()


class Relayed(NamedTuple):
    """What the runner made of a turn: how it ended, and what it told the control plane."""

    outcome: Any
    events: list[tuple[str, dict[str, Any]]]
    #: When each event was read, the runner's own among them.
    times: list[str]
    checkpoints: list[dict[str, Any]]
    sessions: list[str]
    question: threading.Event


def relay(
    client: SandboxManagerClient, at: Mapping[str, Callable[[Any], None]] | None = None
) -> Relayed:
    """Run a turn as the runner does; ``at`` says what to do once an event of a type is relayed.

    It is given the heartbeat, which can hear of a Stop.
    """
    then = at or {}
    told = Relayed(None, [], [], [], [], threading.Event())
    heart = SimpleNamespace(cancel_requested=False, lease_lost=False)

    def append_event(event: Any, **_news: Any) -> None:
        told.events.append((event.event_type, event.payload))
        if event.occurred_at is not None:
            told.times.append(event.occurred_at.isoformat())
        if event.event_type in then:
            then[event.event_type](heart)

    outcome = turn_stream._stream_shared_agent_turn(
        supervisor=client,
        job=SimpleNamespace(  # type: ignore[arg-type]
            job_id="ajob_1",
            thread_id="athr_source",
            task_prompt="work",
            prompt_lead=(0, 0),
            model="glm-5.1",
            reasoning_effort=None,
        ),
        control=SimpleNamespace(  # type: ignore[arg-type]
            append_event=append_event,
            report_turn_resources=lambda sample: told.checkpoints.append(sample),
            report_question_change=told.question.set,
            flush=lambda: None,
            lease_lost=False,
            job_id="ajob_1",
            redactor=SecretRedactor({}),
        ),
        heart=heart,  # type: ignore[arg-type]
        lease_token="lease",
        timeout_s=TURN_S,
        on_saved_session=told.sessions.append,
    )
    return told._replace(outcome=outcome)
