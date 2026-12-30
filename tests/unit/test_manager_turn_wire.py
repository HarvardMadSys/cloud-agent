"""What the runner and the Sandbox Manager send each other for a member's turn, its stream included.

Recorded from the code before this route was a shared ``Call``, over HTTP on a port, since a turn's
answer is read while the turn runs. A line has no type that both sides import: they are given the
same recorded ones here.
"""

from __future__ import annotations

import asyncio
import json
from types import MappingProxyType, SimpleNamespace
from typing import TYPE_CHECKING, Any, NamedTuple

import httpx
import pytest
from tests.support.manager_turns import (
    LINE_S,
    READ_AT,
    RESOURCES,
    FixedRecorder,
    StreamedExchange,
    TurnSupervisor,
    TurnWire,
    relay,
    turn_wire,
)
from tests.support.manager_wire import TOKEN, client_over
from tests.unit.test_agent_runner import _run_shared_boundary_case

from cloud_agent.sandbox_manager.sandbox_manager_client import (
    SandboxManagerClient as ControlPlanesClient,
)
from cloud_agent_host.bounded_output import MAX_PROTOCOL_LINE_BYTES
from cloud_agent_host.cli_events.harness_event import LINE, HarnessEvent
from cloud_agent_host.container.chat_sandbox import RetainedChatLost
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.driver_errors import DriverError, NativeSessionGone
from cloud_agent_host.drivers import TurnResult
from cloud_agent_host.manager_api import turns
from cloud_agent_host.runtimes import RuntimeEffortUnsupportedError
from cloud_agent_host.sandbox_manager_client import SandboxManagerClient, SandboxManagerError
from cloud_agent_host.session_lifecycle import (
    ActivationUnknown,
    SessionBusy,
    SessionInTransition,
    SessionLeaseLost,
)
from cloud_agent_host.supervisor.member_sessions import SharedTurnBoundaryError
from cloud_agent_host.turn import shared_live_attempt, turn_stream
from cloud_agent_host.turn.run_failure import SANDBOX_FAILED, SANDBOX_SERVICE_SILENT
from cloud_agent_shared.contract.manager_sessions import (
    GIVE_INPUT,
    STOP_TURN,
    SharedInputRequest,
    SharedStopTurnRequest,
)

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from cloud_agent_host.sandbox_manager_client import SharedTurnStream

STREAMED = {
    "content-type": "application/x-ndjson",
    "cache-control": "no-store",
    "x-accel-buffering": "no",
    "transfer-encoding": "chunked",
}
COMPLETED = (
    b'{"kind":"result","status":"completed","exit_code":0,'
    b'"native_turn_settled":true,"prompt_lost":false,"raw_tail":"","stderr":"a warning\\n",'
    b'"resources":{"process_observation_complete":true,"tool_calls":[],"closed":true}}\n'
)
FAILED = COMPLETED.replace(
    b'"completed","exit_code":0,"native_turn_settled":true',
    b'"failed","exit_code":1,"native_turn_settled":false',
)
PROMPT_LOST = COMPLETED.replace(
    b'"completed","exit_code":0,"native_turn_settled":true,"prompt_lost":false',
    b'"failed","exit_code":1,"native_turn_settled":true,"prompt_lost":true',
)
CANCELLED = COMPLETED.replace(b'"completed"', b'"cancelled"').replace(
    b'"exit_code":0', b'"exit_code":130'
)


def _line(event_type: str, payload: bytes, more: bytes = b"") -> bytes:
    said = (event_type.encode(), payload, READ_AT.encode(), more)
    return b'{"kind":"event","event_type":"%s","payload":%s,"occurred_at":"%s"%s}\n' % said


HELLO = HarnessEvent("message", {"text": "hello"})
HELLO_LINE = _line("message", b'{"text":"hello"}')
CHECKPOINT = {
    "schema_version": 1,
    "measurement_id": "m-1",
    "report_seq": 1,
    "state": "collecting",
    "window": {},
    "cpu": {},
    "memory": {},
    "storage_io": {},
}
SAVED = b',"saved_session_id":"native-1"'
#: One line of each kind that a turn which completes can send.
EVERY_LINE = (
    b'{"kind":"resource_checkpoint","turn_resources":{"schema_version":1,"measurement_id":"m-1",'
    b'"report_seq":1,"state":"collecting","window":{},"cpu":{},"memory":{},"storage_io":{}}}\n',
    b'{"kind":"question_changed"}\n',
    _line("tool_result", b'{"content":"a\\u2028\\u201cb\\u201d \\ud83d","is_error":false}'),
    _line("message", b'{"text":"hello"}', SAVED),
    _line("model_request", b'{"requests":2}', SAVED),
    COMPLETED.replace(b'"raw_tail":""', b'"raw_tail":"nothing for the runner\\n"'),
)


@pytest.fixture
def supervisor() -> TurnSupervisor:
    return TurnSupervisor()


@pytest.fixture
def wire(supervisor: TurnSupervisor, monkeypatch: pytest.MonkeyPatch) -> Iterator[TurnWire]:
    monkeypatch.setattr(turns, "TurnRecorder", FixedRecorder)
    with turn_wire(supervisor) as opened:
        yield opened


def _start(client: SandboxManagerClient, **asked: Any) -> SharedTurnStream:
    asked = {
        "prompt": "Fix the “login” page",
        "prompt_lead": (7, 3),
        "model": "glm-5.1",
        "reasoning_effort": None,
        **asked,
    }
    return client.start_shared_turn("athr_source", token="lease", read_timeout_s=LINE_S, **asked)


def _refused(client: SandboxManagerClient, **asked: Any) -> SandboxManagerError:
    with pytest.raises(SandboxManagerError) as refusal:
        _start(client, **asked)
    return refusal.value


def _answered(wire: TurnWire) -> StreamedExchange:
    """The one exchange of ``wire``, whose answer has been read."""
    (exchange,) = wire.exchanges
    return exchange


def test_a_turn_and_every_line_of_a_run_that_completes(wire, supervisor):
    turn = supervisor.turn
    supervisor.checkpoints = [CHECKPOINT]
    turn.question_changes = 1
    turn.late = [HarnessEvent("model_request", {"requests": 2})]

    stream = _start(wire.client)
    lines = stream.frames()
    read = [next(lines), next(lines)]
    # What the agent escaped by half stays as it was, and a line that is no event is not sent.
    turn.say(
        HarnessEvent("tool_result", {"content": "a\u2028“b” \ud83d", "is_error": False}),
        HarnessEvent(LINE, {}, raw_line="nothing for the runner\n"),
    )
    read.append(next(lines))
    turn.saved_session_id = "native-1"
    turn.say(HELLO)
    read.append(next(lines))
    turn.end()
    read.extend(lines)
    stream.close()

    exchange = _answered(wire)
    assert (exchange.method, exchange.path) == ("POST", "/shared-sandboxes/athr_source/turn")
    assert exchange.body == (
        '{"token":"lease","prompt":"Fix the “login” page","prompt_lead":[7,3],'
        '"model":"glm-5.1","reasoning_effort":null}'.encode()
    )
    assert exchange.sent_as == "application/json"
    assert exchange.timeouts == {"connect": 180.0, "read": LINE_S, "write": 180.0, "pool": 180.0}
    assert (exchange.status, exchange.answered_as) == (200, STREAMED)
    assert tuple(bytes(exchange.answer).splitlines(keepends=True)) == EVERY_LINE
    assert read == [json.loads(line) for line in exchange.answer.splitlines()]

    asked = {
        "prompt": "Fix the “login” page",
        "prompt_lead": (7, 3),
        "model": "glm-5.1",
        "reasoning_effort": None,
    }
    assert supervisor.calls == [
        ("start_turn", "athr_source", "lease", asked),
        ("complete_turn", "athr_source", "lease"),
    ]


def test_a_turn_whose_agent_is_silent_for_a_while(wire, supervisor):
    """Nothing is sent for the silence."""
    turn = supervisor.turn
    turn.say(HELLO)

    stream = _start(wire.client)
    lines = stream.frames()
    next(lines)
    turn.fall_silent()
    turn.say(HELLO)
    turn.end()
    list(lines)
    stream.close()

    assert bytes(_answered(wire).answer) == HELLO_LINE + HELLO_LINE + COMPLETED


def _failed(detail: str, *, readable: bool = False, gone: bool = False, closed: bool) -> bytes:
    return (
        b'{"kind":"error","detail":%s,"owner_readable":%s,"session_gone":%s,'
        b'"resources":{"process_observation_complete":true,"tool_calls":[],"closed":%s}}\n'
    ) % tuple(json.dumps(said).encode() for said in (detail, readable, gone, closed))


@pytest.mark.parametrize(
    ("failure", "at_the_boundary", "last"),
    [
        (
            DriverError("the pipe “stdin” broke"),
            False,
            _failed("the pipe “stdin” broke", closed=True),
        ),
        (
            NativeSessionGone("the session is gone"),
            False,
            _failed("the session is gone", readable=True, gone=True, closed=True),
        ),
        (
            SharedTurnBoundaryError("a write was not normalized", SimpleNamespace()),  # type: ignore[arg-type]
            True,
            _failed("a write was not normalized", closed=True),
        ),
        (
            SessionLeaseLost("the lease is stale"),
            True,
            _failed("the lease is stale", readable=True, closed=False),
        ),
    ],
    ids=["driver", "session gone", "boundary", "boundary without telemetry"],
)
def test_the_last_line_of_a_turn_that_fails(
    wire, supervisor, monkeypatch, failure, at_the_boundary, last
):
    supervisor.turn.say(HELLO)
    if at_the_boundary:
        supervisor.boundary_failure = failure
        supervisor.turn.end()
        monkeypatch.setattr(supervisor, "abort_turn", lambda *_turn: None)
    else:
        supervisor.turn.say(failure)

    stream = _start(wire.client)
    read = list(stream.frames())
    stream.close()

    exchange = _answered(wire)
    # The status went out before the turn ran.
    assert (exchange.status, exchange.answered_as) == (200, STREAMED)
    assert bytes(exchange.answer) == HELLO_LINE + last
    assert read[-1] == json.loads(last)


@pytest.mark.parametrize(
    ("result", "last"),
    [
        (TurnResult("failed", "", 1), FAILED),
        (
            TurnResult("failed", "refused", 1, native_turn_settled=True, prompt_lost=True),
            PROMPT_LOST,
        ),
    ],
    ids=["failed", "prompt lost"],
)
def test_the_result_of_a_run_that_does_not_complete(wire, supervisor, result, last):
    supervisor.turn.result = result
    supervisor.turn.end()

    stream = _start(wire.client)
    list(stream.frames())
    stream.close()

    assert bytes(_answered(wire).answer) == last


def test_an_answer_longer_than_one_line_may_be_does_not_fail_its_turn(wire, supervisor):
    """Its messages went as events, so the result does not repeat them."""
    answer = "答" * (6 * 2**20)
    assert len(json.dumps(answer)) > MAX_PROTOCOL_LINE_BYTES * 4
    supervisor.turn.result = TurnResult("completed", answer, 0, native_turn_settled=True)
    supervisor.turn.end()

    relayed = relay(wire.client)

    assert relayed.outcome.exit_code == 0
    assert bytes(_answered(wire).answer) == COMPLETED


class Refused(NamedTuple):
    """A failure to start the turn, the answer that it becomes, and what the runner reads of it."""

    failure: Exception
    status: int
    #: Its code; ``None`` for a failure that is no refusal of the call.
    code: str | None
    #: The answer's headers besides its content type and the code.
    told: Mapping[str, str] = MappingProxyType({})
    owner_readable: bool = False
    detail: str | None = None


READABLE = {"x-sandbox-owner-readable": "1"}


def _conflicted(failure: Exception, code: str) -> Refused:
    return Refused(failure, 409, code, READABLE, owner_readable=True)


REFUSALS = {
    "busy": _conflicted(SessionBusy("another turn is active"), "busy"),
    "transition": _conflicted(SessionInTransition("a check runs"), "transition"),
    "lease lost": _conflicted(SessionLeaseLost("the lease is stale"), "lease_lost"),
    "activation unknown": _conflicted(ActivationUnknown(), "activation_unknown"),
    "gone": Refused(
        RetainedChatLost("the chat is gone"), 410, "gone", READABLE, owner_readable=True
    ),
    "session gone": Refused(
        NativeSessionGone("the session is gone"), 410, "gone", READABLE, owner_readable=True
    ),
    "value": Refused(ValueError("no such model"), 422, "invalid"),
    "effort": Refused(
        RuntimeEffortUnsupportedError("no such effort"), 422, None, READABLE, owner_readable=True
    ),
    "sandbox": Refused(SandboxError("x" * 400), 503, "unavailable", detail="x" * 300),
    "driver": Refused(DriverError("the CLI exited"), 503, "unavailable"),
    "unexpected": Refused(
        RuntimeError("unexpected"),
        500,
        None,
        detail=(
            "sandbox manager failed unexpectedly "
            "(RuntimeError in POST /shared-sandboxes/{thread_id}/turn)"
        ),
    ),
}


@pytest.mark.parametrize("expected", REFUSALS.values(), ids=REFUSALS.keys())
def test_a_turn_that_is_refused(wire, supervisor, expected):
    supervisor.failure = expected.failure

    refusal = _refused(wire.client)

    detail = expected.detail or str(expected.failure)
    exchange = _answered(wire)
    assert exchange.status == expected.status
    assert json.loads(exchange.answer) == {"detail": detail}
    named = {} if expected.code is None else {"x-refusal": expected.code}
    assert exchange.answered_as == {"content-type": "application/json", **named, **expected.told}

    assert (refusal.status_code, refusal.message) == (expected.status, detail)
    assert refusal.owner_readable is expected.owner_readable
    assert (refusal.timed_out, refusal.not_served) == (False, False)
    assert (refusal.refusal and refusal.refusal.code) == expected.code
    # No turn says what it did to the container.
    assert (refusal.facts and vars(refusal.facts)) == (
        {"container_action": None} if expected.status == 409 else None
    )


@pytest.mark.parametrize(
    ("asked", "problem"),
    [
        ({"prompt": "é" * 2_000_001}, "prompt: String should have at most 2000000 characters"),
        ({"prompt": ""}, "prompt: String should have at least 1 character"),
        (
            {"prompt_lead": (-1, 0)},
            "prompt_lead.0: Input should be greater than or equal to 0",
        ),
        ({"model": "m" * 257}, "model: String should have at most 256 characters"),
        (
            {"reasoning_effort": "e" * 65},
            "reasoning_effort: String should have at most 64 characters",
        ),
    ],
    ids=["prompt", "no prompt", "lead", "model", "effort"],
)
def test_a_turn_over_a_limit_is_refused_before_it_starts(wire, supervisor, asked, problem):
    refusal = _refused(wire.client, **asked)

    exchange = _answered(wire)
    assert exchange.status == refusal.status_code == 422
    assert exchange.answered_as == {"content-type": "application/json"}
    ((place, said),) = [
        (problem["loc"], problem["msg"]) for problem in json.loads(exchange.answer)["detail"]
    ]
    assert problem == f"{'.'.join(map(str, place[1:]))}: {said}"
    assert refusal.message.startswith("shared Session Supervisor rejected the turn: HTTP 422 ")
    assert refusal.message.endswith(f" ({problem})")
    assert not refusal.owner_readable
    assert supervisor.calls == []


def test_the_longest_prompt_is_taken(wire, supervisor):
    supervisor.turn.end()

    stream = _start(wire.client, prompt="é" * 2_000_000, reasoning_effort="high")
    list(stream.frames())
    stream.close()

    ((_step, _thread_id, _token, asked), _completed) = supervisor.calls
    assert (len(asked["prompt"]), asked["reasoning_effort"]) == (2_000_000, "high")
    # Each character as its two bytes, without an escape.
    assert 4_000_000 < len(_answered(wire).body) < 4_000_200


# ── the runner's relay of a turn that something happens to ──────────────────────────────────


STARTED = ("lifecycle", {"phase": "turn_started"})
SAID_HELLO = ("message", {"text": "hello"})


def test_a_stop_while_a_turn_runs(wire, supervisor):
    """The runner asks for the interrupt beside the stream, and reads the stream to its result."""
    supervisor.turn.say(HELLO)

    relayed = relay(
        wire.client, {"message": lambda heart: setattr(heart, "cancel_requested", True)}
    )

    turn, interrupt = wire.exchanges
    assert (interrupt.method, interrupt.path) == (
        "POST",
        "/shared-sandboxes/athr_source/interrupt",
    )
    assert (interrupt.body, interrupt.status) == (b'{"token":"lease"}', 200)
    assert turn.timeouts["read"] == LINE_S
    assert bytes(turn.answer) == HELLO_LINE + CANCELLED
    assert (relayed.outcome.exit_code, relayed.outcome.settled_stop) == (130, True)
    assert relayed.events == [STARTED, SAID_HELLO, ("lifecycle", {"phase": "cancelled_by_owner"})]
    assert [step for step, *_ in supervisor.calls] == ["start_turn", "interrupt", "complete_turn"]


async def _sent(host: ControlPlanesClient, call: Any, request: Any) -> dict[str, Any]:
    answer = await host.send(call, request, thread_id="athr_source")
    return answer.model_dump()


def test_a_stop_that_the_control_plane_sends(wire, supervisor):
    """It names the attempt, and the runner learns of it from the turn's own result."""
    control_plane = ControlPlanesClient(wire.address, TOKEN)
    answers: list[dict[str, Any]] = []

    def stop(_heart: Any) -> None:
        answers.append(
            asyncio.run(_sent(control_plane, STOP_TURN, SharedStopTurnRequest(owner="attempt:1")))
        )

    supervisor.turn.say(HELLO)
    relayed = relay(wire.client, {"message": stop})

    assert answers == [{"interrupted": True}]
    assert bytes(_answered(wire).answer) == HELLO_LINE + CANCELLED
    assert relayed.outcome.exit_code == 130
    assert supervisor.calls[1] == ("stop_turn", "athr_source", "attempt:1")


def test_a_message_sent_into_a_turn(wire, supervisor):
    """The control plane's own request brings it, and the turn's stream says that it was read."""
    control_plane = ControlPlanesClient(wire.address, TOKEN)
    answers: list[dict[str, Any]] = []

    def send(_heart: Any) -> None:
        said = SharedInputRequest(owner="attempt:1", message_id="amsg_1", text="use “uv”")
        answers.append(asyncio.run(_sent(control_plane, GIVE_INPUT, said)))

    supervisor.turn.say(HELLO)
    relayed = relay(
        wire.client, {"message": send, "user_message": lambda _heart: supervisor.turn.end()}
    )

    assert answers == [{"accepted": True, "reason": None}]
    assert bytes(_answered(wire).answer) == (
        HELLO_LINE
        + _line("user_message", b'{"id":"amsg_1","text":"use \\u201cuv\\u201d"}')
        + COMPLETED
    )
    assert relayed.outcome.exit_code == 0
    assert relayed.events == [
        STARTED,
        SAID_HELLO,
        ("user_message", {"id": "amsg_1", "text": "use “uv”"}),
    ]
    assert supervisor.calls[1] == ("inject_input", "athr_source", "attempt:1", "amsg_1")


def test_a_stream_that_is_cut(wire, supervisor):
    """The runner fails the turn as one whose manager went away, and the manager aborts it."""
    supervisor.turn.say(HELLO)

    with pytest.raises(SandboxManagerError) as cut:
        relay(wire.client, {"message": lambda _heart: wire.cut()})

    exchange = _answered(wire)
    assert (exchange.status, bytes(exchange.answer)) == (200, HELLO_LINE)
    assert (cut.value.status_code, cut.value.timed_out, cut.value.not_served) == (502, False, True)
    assert isinstance(cut.value.__cause__, httpx.RemoteProtocolError | httpx.ReadError)
    assert supervisor.aborted.wait(10)


def test_a_runner_that_goes_away(wire, supervisor):
    supervisor.turn.say(HELLO)
    stream = _start(wire.client)
    assert next(stream.frames())["kind"] == "event"

    stream.close()

    assert supervisor.aborted.wait(10)
    assert [step for step, *_ in supervisor.calls] == ["start_turn", "abort_turn"]


def test_a_line_longer_than_the_runner_reads(wire, supervisor):
    supervisor.turn.say(HELLO, HarnessEvent("message", {"text": "x" * MAX_PROTOCOL_LINE_BYTES * 4}))

    with pytest.raises(SandboxManagerError, match="output record exceeds the byte limit") as cut:
        relay(wire.client)

    assert (cut.value.status_code, cut.value.not_served) == (502, False)
    assert isinstance(cut.value.__cause__, SandboxError)
    assert supervisor.aborted.wait(10)


# ── what the runner makes of an answer that no manager here gives ───────────────────────────


class _Body(httpx.SyncByteStream):
    """An answer's bytes, chunk by chunk, and how reading them ends."""

    def __init__(self, *chunks: bytes | Exception) -> None:
        self._chunks = chunks

    def __iter__(self) -> Iterator[bytes]:
        for chunk in self._chunks:
            if isinstance(chunk, Exception):
                raise chunk
            yield chunk


def _reading(*chunks: bytes | Exception) -> SandboxManagerClient:
    return client_over(lambda _request: httpx.Response(200, stream=_Body(*chunks)))


BROKEN = httpx.RemoteProtocolError("peer closed connection")


@pytest.mark.parametrize(
    ("chunks", "read"),
    [
        ((b"",), []),
        ((b"\n \r\n" + HELLO_LINE,), [HELLO_LINE]),
        (
            (HELLO_LINE[:30], HELLO_LINE[30:] + CANCELLED[:9], CANCELLED[9:]),
            [HELLO_LINE, CANCELLED],
        ),
        # A last line needs no end, and a character may come in two parts.
        (('{"kind":"é'.encode()[:-1], 'é"}'.encode()[1:]), ['{"kind":"é"}'.encode()]),
        # One line, whatever ends a line elsewhere.
        (('{"a":"\u2028\u0085"}\n'.encode(),), ['{"a":"\u2028\u0085"}'.encode()]),
        ((b'{"kind":"result","added":1}\n',), [b'{"kind":"result","added":1}']),
    ],
    ids=["nothing", "blank lines", "split lines", "split character", "separators", "unknown field"],
)
def test_how_the_lines_of_a_stream_are_read(chunks, read):
    assert list(_start(_reading(*chunks)).frames()) == [json.loads(line) for line in read]


@pytest.mark.parametrize(
    ("chunks", "said", "not_served"),
    [
        ((HELLO_LINE, b"{"), "shared turn returned invalid JSON", False),
        ((HELLO_LINE, b"[1]\n"), "shared turn returned an invalid frame", False),
        ((b'{"kind":"other"}\n',), "shared turn returned an unknown frame", False),
        ((HELLO_LINE,), "shared turn ended without a result", False),
        ((HELLO_LINE, BROKEN), "peer closed connection", True),
        ((HELLO_LINE, HELLO_LINE[:20], BROKEN), "peer closed connection", True),
        ((httpx.ReadTimeout("timed out"),), "timed out", True),
    ],
    ids=["cut line", "no object", "unknown kind", "no result", "cut", "cut in a line", "silent"],
)
def test_a_stream_without_an_end_fails_the_turn(chunks, said, not_served):
    with pytest.raises(SandboxManagerError) as failure:
        relay(_reading(*chunks))

    assert (failure.value.status_code, failure.value.message) == (502, said)
    assert (failure.value.timed_out, failure.value.not_served) == (False, not_served)


def test_what_the_runner_reads_of_every_line():
    """From the bytes that a manager sends in the recordings above, so neither side differs."""
    relayed = relay(_reading(*EVERY_LINE))

    assert relayed.events == [
        STARTED,
        ("tool_result", {"content": "a\u2028“b” \ufffd", "is_error": False}),
        SAID_HELLO,
        ("model_request", {"requests": 2}),
    ]
    assert relayed.times[1:] == [READ_AT] * 3
    assert relayed.question.wait(10)
    assert (relayed.checkpoints, relayed.sessions) == ([CHECKPOINT], ["native-1"] * 2)
    outcome = relayed.outcome
    assert (outcome.exit_code, outcome.reported_failure) == (0, None)
    assert outcome.tail == "nothing for the runner\na warning\n"
    assert outcome.native_boundary
    assert outcome.result_frame["resources"] == {**RESOURCES, "closed": True}


@pytest.mark.parametrize(
    ("last", "reported", "gone", "prompt_lost", "settled"),
    [
        (_failed("a pipe broke", closed=True), SANDBOX_FAILED, False, False, False),
        (
            _failed("the lease is stale", readable=True, closed=False),
            "sandbox failed: the lease is stale",
            False,
            False,
            False,
        ),
        (
            _failed("the session is gone", readable=True, gone=True, closed=True),
            "the session is gone",
            True,
            False,
            False,
        ),
        (FAILED, None, False, False, False),
        (PROMPT_LOST, None, False, True, True),
    ],
    ids=["hidden", "readable", "session gone", "failed", "prompt lost"],
)
def test_what_the_runner_reads_of_a_turn_that_failed(last, reported, gone, prompt_lost, settled):
    outcome = relay(_reading(HELLO_LINE, last)).outcome

    assert (outcome.exit_code, outcome.reported_failure) == (1, reported)
    assert (outcome.session_gone, outcome.prompt_lost) == (gone, prompt_lost)
    assert outcome.settled_failure is settled


def test_a_stream_cut_after_its_result_has_ended():
    assert relay(_reading(COMPLETED, BROKEN)).outcome.exit_code == 0


def _unanswered(failure: Exception) -> SandboxManagerClient:
    def fail(_request: httpx.Request) -> httpx.Response:
        raise failure

    return client_over(fail)


@pytest.mark.parametrize("failure", [httpx.ConnectError("no route"), BROKEN])
def test_a_manager_that_does_not_answer(failure):
    refusal = _refused(_unanswered(failure))

    assert (refusal.status_code, refusal.message) == (
        503,
        "shared Session Supervisor is unavailable",
    )
    assert (refusal.timed_out, refusal.not_served) == (False, True)


@pytest.mark.parametrize("failure", [httpx.ReadTimeout("slow"), httpx.WriteTimeout("slow")])
def test_a_turn_that_gets_no_answer_never_says_timed_out(monkeypatch, failure):
    """The owner would read another message.

    Only an error that is ``not_served`` tells the owner that the sandbox service stopped
    responding, and one that says ``timed_out``, as those of the other calls do, is not.
    """
    client = _unanswered(failure)
    refusal = _refused(client)
    assert (refusal.status_code, refusal.timed_out, refusal.not_served) == (503, False, True)
    with pytest.raises(SandboxManagerError) as other:
        client.interrupt_shared("athr_source", token="lease")
    assert (other.value.status_code, other.value.timed_out, other.value.not_served) == (
        503,
        True,
        False,
    )

    def configure(control: Any, supervisor: Any, _finish: Any) -> None:
        control.lease_lost = False
        supervisor.start_shared_turn.side_effect = client.start_shared_turn
        relayed = turn_stream._stream_shared_agent_turn
        monkeypatch.setattr(shared_live_attempt, "_stream_shared_agent_turn", relayed)

    *_, finish = _run_shared_boundary_case(monkeypatch, 0, None, "codex", configure=configure)

    finish.assert_called_once_with("failed", SANDBOX_SERVICE_SILENT, base_sha="a" * 40)


def test_an_answer_that_brings_no_sentence():
    refusal = _refused(client_over(lambda _request: httpx.Response(502, content=b"<html>")))

    assert refusal.message == "shared Session Supervisor rejected the turn: HTTP 502 Bad Gateway"
    assert (refusal.owner_readable, refusal.not_served) == (False, False)
