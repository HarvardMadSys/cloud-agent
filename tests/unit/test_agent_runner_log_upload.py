"""How a turn's log reaches the control plane, and what a turn does when it cannot."""

from __future__ import annotations

import contextlib
import json
import threading
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from tests.support.record_plane import RecordPlane, client_of, part
from tests.support.runner_fakes import settlements
from tests.unit.test_agent_runner import (  # noqa: F401 - the autouse pytest fixture
    _JOB,
    _LEASE_TTL_S,
    _Control,
    _reset_profiling_cache,
    _run_shared_boundary_case,
    _Stream,
    _Supervisor,
    _virtual_clock,
)
from tests.unit.test_secret_redaction import STRADDLED, held_pieces

from cloud_agent_host import control_plane_client, normalized_event, question_change_signals
from cloud_agent_host.claimed_job import LeaseLost
from cloud_agent_host.normalized_event import NormalizedEvent
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.turn import shared_live_attempt, turn_stream
from cloud_agent_shared.errors import SourceRefused
from cloud_agent_shared.event_payloads import SESSION_TITLE
from cloud_agent_shared.secret_redaction import SecretRedactor
from cloud_agent_shared.shared_protocol import ABANDON_DETAIL_MAX_CHARS
from cloud_agent_shared.subscription_models import MODELS_LISTED
from cloud_agent_shared.trajectory.records import Open


def test_a_lease_an_event_upload_lost_ends_the_turn_at_once():
    """Uploads are not waited for, so the loop reads the sender's flag beside the heartbeat's."""

    class _Refused(_Control):
        def append_event(self, event, *, news=None):
            super().append_event(event, news=news)
            if event.event_type == "assistant":
                self.lease_lost = True

    supervisor = _Supervisor(
        [
            {"kind": "event", "event_type": "assistant", "payload": {"text": "one"}},
            {"kind": "event", "event_type": "assistant", "payload": {"text": "two"}},
            {"kind": "result", "status": "completed", "exit_code": 0},
        ]
    )
    control = _Refused()
    with pytest.raises(LeaseLost):
        turn_stream._stream_shared_agent_turn(
            supervisor=supervisor,
            job=_JOB,
            control=control,
            heart=SimpleNamespace(cancel_requested=False, lease_lost=False),
            lease_token="lease",
            timeout_s=30,
        )

    assert supervisor.interrupted is True
    assert control.events == [
        ("lifecycle", {"phase": "turn_started"}),
        ("assistant", {"text": "one"}),
    ]


@pytest.mark.parametrize(
    ("failures", "detail"), [(1, "1 tool call failed"), (2, "2 tool calls failed")]
)
def test_a_turn_counts_its_failed_tool_calls_in_its_last_event(failures, detail):
    failed = {"tool_use_id": "t1", "is_error": True, "content": "denied"}
    frame = {"kind": "event", "event_type": "tool_result", "payload": failed}
    control = _Control()
    turn_stream._stream_shared_agent_turn(
        supervisor=_Supervisor(
            [*[frame] * failures, {"kind": "result", "status": "completed", "exit_code": 0}]
        ),
        job=_JOB,
        control=control,
        heart=SimpleNamespace(cancel_requested=False, lease_lost=False),
        lease_token="lease",
        timeout_s=30,
    )

    assert control.events[-1] == ("error", {"detail": detail, "first": "denied"})


def test_question_hint_is_best_effort_but_409_still_loses_the_lease():
    outcomes = []

    def endpoint(request):
        outcomes.append(request)
        if len(outcomes) == 1:
            return httpx.Response(503, json={"detail": "busy"})
        if len(outcomes) == 2:
            raise httpx.ConnectTimeout("no route", request=request)
        return httpx.Response(409, json={"detail": "lease expired"})

    control = client_of(endpoint, job_id="ajob_questions")
    try:
        control.report_question_change()
        control.report_question_change()
        with pytest.raises(LeaseLost):
            control.report_question_change()
    finally:
        control.close()

    assert len(outcomes) == 3
    assert outcomes[0].url.path == "/v1/agent/worker/jobs/ajob_questions/questions:changed"
    assert outcomes[0].extensions["timeout"] == dict.fromkeys(
        ("connect", "read", "write", "pool"), 2.0
    )


def test_a_question_change_frame_is_reported():
    class _QuestionControl(_Control):
        def __init__(self):
            super().__init__()
            self.question_hints = []
            self.hinted = threading.Event()

        def report_question_change(self):
            self.question_hints.append(1)
            self.hinted.set()

    control = _QuestionControl()
    supervisor = _Supervisor(
        [
            {"kind": "question_changed"},
            {"kind": "result", "status": "completed", "exit_code": 0},
        ]
    )
    result = turn_stream._stream_shared_agent_turn(
        supervisor=supervisor,
        job=_JOB,
        control=control,
        heart=SimpleNamespace(cancel_requested=False, lease_lost=False),
        lease_token="lease",
        timeout_s=30,
    )

    assert result[0] == 0
    assert control.hinted.wait(2)
    assert control.question_hints == [1]
    assert control.events == [("lifecycle", {"phase": "turn_started"})]


def test_question_hint_thread_start_failure_does_not_fail_the_shared_turn(monkeypatch, caplog):
    """A failed best-effort worker start is contained and the next hint recovers."""
    reported = threading.Event()

    class _QuestionControl(_Control):
        def __init__(self):
            super().__init__()
            self.question_hints = []

        def report_question_change(self):
            self.question_hints.append(1)
            reported.set()

    control = _QuestionControl()
    relay_type = question_change_signals.QuestionHintRelay
    relays = []

    def capture_relay(*args):
        relay = relay_type(*args)
        relays.append(relay)
        return relay

    monkeypatch.setattr(question_change_signals, "QuestionHintRelay", capture_relay)
    original_start = threading.Thread.start
    starts = 0

    def fail_first_hint_start(thread):
        nonlocal starts
        if thread.name == "question-hint":
            starts += 1
            if starts == 1:
                raise RuntimeError("can't start new thread")
        return original_start(thread)

    monkeypatch.setattr(threading.Thread, "start", fail_first_hint_start)
    supervisor = _Supervisor(
        [
            {"kind": "question_changed"},
            {"kind": "question_changed"},
            {"kind": "result", "status": "completed", "exit_code": 0},
        ]
    )

    result = turn_stream._stream_shared_agent_turn(
        supervisor=supervisor,
        job=_JOB,
        control=control,
        heart=SimpleNamespace(cancel_requested=False, lease_lost=False),
        lease_token="lease",
        timeout_s=30,
    )

    assert result[0] == 0
    assert reported.wait(2)
    assert starts == 2
    assert control.question_hints == [1]
    assert [
        (getattr(record, "event", None), getattr(record, "error_type", None))
        for record in caplog.records
        if getattr(record, "event", None) == "question_hint_worker_start_failed"
    ] == [("question_hint_worker_start_failed", "RuntimeError")]
    assert supervisor.interrupted is False
    assert control.events == [("lifecycle", {"phase": "turn_started"})]
    assert len(relays) == 1
    relay = relays[0]
    deadline = threading.Event()
    for _ in range(200):
        with relay._lock:
            if not relay._in_flight and not relay._pending:
                break
        deadline.wait(0.005)
    with relay._lock:
        assert relay._in_flight is False
        assert relay._pending is False


def test_a_fenced_question_hint_stops_the_shared_turn(monkeypatch):
    """The loop reads the relay's fence beside the heartbeat's, before any frame."""

    class _FencedRelay:
        lease_lost = True

        def report_question_change(self):
            raise AssertionError("a fenced relay never posts another hint")

        def close(self):
            pass

    monkeypatch.setattr(
        question_change_signals,
        "QuestionHintRelay",
        lambda _control: _FencedRelay(),
    )
    supervisor = _Supervisor([{"kind": "result", "status": "completed", "exit_code": 0}])
    with pytest.raises(LeaseLost):
        turn_stream._stream_shared_agent_turn(
            supervisor=supervisor,
            job=_JOB,
            control=_Control(),
            heart=SimpleNamespace(cancel_requested=False, lease_lost=False),
            lease_token="lease",
            timeout_s=30,
        )

    assert supervisor.interrupted is True


def _run_over(monkeypatch, plane: RecordPlane) -> tuple[Any, ...]:
    """Run a turn in which the agent says ``hi``, and whose log goes to ``plane``."""
    real = client_of(plane)
    stream = _Stream(
        [
            {"kind": "event", "event_type": "message", "payload": {"text": "hi"}},
            {"kind": "result", "status": "completed", "exit_code": 0},
        ]
    )
    stream_turn = turn_stream._stream_shared_agent_turn

    def configure(control, supervisor, finish):
        control.append_event.side_effect = real.append_event
        control.flush.side_effect = real.flush
        control.lease_lost = False
        # The real finish delivers whatever the turn still has queued first.
        finish.side_effect = lambda *_args, **_kwargs: real.flush()
        supervisor.start_shared_turn.return_value = stream
        monkeypatch.setattr(shared_live_attempt, "_stream_shared_agent_turn", stream_turn)

    try:
        return _run_shared_boundary_case(monkeypatch, 0, None, "claude-code", configure=configure)
    finally:
        real.close()


def _tells(request: httpx.Request, said: str) -> bool:
    return any(record.get("output") == said for record in json.loads(request.content)["records"])


def test_a_control_plane_restart_mid_turn_does_not_lose_the_turn(monkeypatch):
    """An upload refused for ten seconds is sent again; the turn still settles."""
    clock = _virtual_clock(monkeypatch)
    refused: list[int] = []

    def answer(request: httpx.Request) -> None:
        if _tells(request, "hi") and clock.now < 10:
            refused.append(json.loads(request.content)["number"])
            raise httpx.ConnectError("connection refused", request=request)

    plane = RecordPlane(answer)
    result, control, supervisor, finish = _run_over(monkeypatch, plane)

    assert result == 0
    finish.assert_called_once()
    assert finish.call_args.args[0] == "succeeded"
    supervisor.abandon_shared.assert_not_called()
    control.abandon_chat_sandbox.assert_not_called()
    assert len(refused) > 2 and clock.now >= 10
    # Every try carried the same number, so the log holds it once.
    assert set(refused) == {refused[0]}
    assert sorted(set(plane.numbers())) == list(range(1, max(plane.numbers()) + 1))
    assert plane.said("text") == ["hi"]


def test_a_turn_whose_log_cannot_be_stored_fails_instead_of_settling(monkeypatch):
    """Uploads run beside the stream, and the bounded retry still ends the turn."""
    clock = _virtual_clock(monkeypatch)

    def answer(request: httpx.Request) -> None:
        if _tells(request, "hi"):
            raise httpx.ConnectError("connection refused", request=request)

    plane = RecordPlane(answer)
    result, control, supervisor, finish = _run_over(monkeypatch, plane)

    assert result == 2
    finish.assert_called_once()
    assert finish.call_args.args[0] == "failed"
    assert finish.call_args.args[1].endswith(": the control plane did not answer")
    assert settlements(supervisor) == []
    control.settle_chat_sandbox.assert_not_called()
    assert control.abandon_chat_sandbox.call_args.kwargs["lost"] is True
    assert clock.now <= control_plane_client._UPLOAD_RETRY_BUDGET_S + _LEASE_TTL_S
    last = plane.records()[-1]
    assert isinstance(last, Open) and last.name == "error"


@pytest.mark.parametrize(
    ("answers", "outcome", "requests"),
    [
        ([httpx.ConnectError("refused"), 502, 503, 201], None, 4),
        ([408, 429, 500, 504, 201], None, 5),
        ([409], LeaseLost, 1),
        ([422], httpx.HTTPStatusError, 1),
    ],
)
def test_an_upload_is_sent_again_only_where_that_can_help(monkeypatch, answers, outcome, requests):
    """Transient refusals back off and are tried again; a fence or a rejection is not."""
    clock = _virtual_clock(monkeypatch)
    pending = list(answers)
    tries: list[float] = []

    def answer(_request: httpx.Request) -> int:
        tries.append(clock.now)
        answered = pending.pop(0)
        if isinstance(answered, Exception):
            raise answered
        return answered

    plane = RecordPlane(answer)
    control = client_of(plane)
    try:
        with contextlib.nullcontext() if outcome is None else pytest.raises(outcome):
            control.append_event(part(0))
            control.flush()
    finally:
        control.close()

    assert plane.numbers() == [1] * requests
    # When each try was sent: after 1, 2, 4 and 8 seconds more.
    assert tries == pytest.approx([0.0, 1.0, 3.0, 7.0, 15.0][:requests])


#: How far into the value each cut falls: the fewest characters a piece holds,
#: and all but that many.
_INSIDE = (12, len(STRADDLED) - 12)


def _straddling(limit: int, inside: int, *, head: bool = True) -> str:
    """Text whose first ``limit`` characters (its last, for a tail) end ``inside`` the value."""
    if head:
        text = "x" * (limit - inside) + STRADDLED + "z" * 100
    else:
        text = "z" * 100 + STRADDLED + "x" * (limit - inside)
    # A cut made before masking kept a piece of the value.
    assert held_pieces(text[:limit] if head else text[-limit:])
    return text


def _masking_control(plane: RecordPlane) -> control_plane_client.ControlPlane:
    """A real worker client masking ``STRADDLED``, whose only wire is ``plane``."""
    control = client_of(plane)
    control.add_secrets({"API_KEY": STRADDLED})
    return control


def _left_to_runner(event_type: str, field: str, limit: int, **payload: Any) -> tuple[Any, ...]:
    """A driver's event whose ``field`` it leaves for the runner to cut, as ``_CUTS`` holds it."""

    def frames(inside: int) -> list[dict[str, Any]]:
        sent = {**payload, field: _straddling(limit, inside)}
        return [
            {
                "kind": "event",
                "event_type": event_type,
                "payload": normalized_event.cut_by_runner(sent, **{field: limit}),
            },
            {"kind": "result", "status": "completed", "exit_code": 0},
        ]

    def kept(plane: RecordPlane, _outcome: tuple[Any, ...]) -> str:
        named = payload.get("phase", event_type)
        (record,) = [
            record
            for record in plane.records()
            if isinstance(record, Open) and record.name == named
        ]
        return record.output

    return frames, kept, limit


#: Each cut a turn's stream makes: the frames whose text it cuts, what the cut
#: keeps (from the turn's log and the stream's outcome), and its length.
_CUTS = {
    # A failed tool's output, quoted in the summary of the turn's failed tools.
    "tool error": (
        lambda inside: [
            {
                "kind": "event",
                "event_type": "tool_result",
                "payload": {
                    "tool_use_id": "t1",
                    "is_error": True,
                    "content": _straddling(200, inside),
                },
            },
            {"kind": "result", "status": "completed", "exit_code": 0},
        ],
        lambda _plane, outcome: outcome[2][0],
        200,
    ),
    # The CLI's stderr, which the output tail keeps the end of.
    "stderr": (
        lambda inside: [
            {
                "kind": "result",
                "status": "failed",
                "exit_code": 1,
                "stderr": _straddling(2000, inside, head=False),
            }
        ],
        lambda _plane, outcome: outcome[1],
        2000,
    ),
    # The sandbox manager's reason, when it is written for the owner.
    "quoted sandbox error": (
        lambda inside: [
            {"kind": "error", "detail": _straddling(900, inside), "owner_readable": True}
        ],
        lambda _plane, outcome: outcome[4].removeprefix("sandbox failed: "),
        900,
    ),
    # The CLI's own error, as the turn's failure quotes it.
    "agent error": (
        lambda inside: [
            {"kind": "event", "event_type": "error", "payload": {"text": _straddling(900, inside)}},
            {"kind": "result", "status": "failed", "exit_code": 1},
        ],
        lambda _plane, outcome: outcome[4].removeprefix("agent reported an error: "),
        900,
    ),
    # A line the adapter did not recognize, as the sandbox manager sends it.
    "raw line": _left_to_runner("raw", "text", normalized_event.RAW_TEXT_CHARS, reason="not json"),
    # A tool's output and a compaction's summary, as the drivers leave them
    # to the runner.
    "tool output": _left_to_runner("tool_result", "content", 4000, tool_use_id="t1"),
    "summary": _left_to_runner("lifecycle", "text", 4000, phase="compaction_summary"),
    # What the CLI printed last, whose end an attempt quotes from the output tail.
    "output tail": (
        lambda inside: [
            {
                "kind": "result",
                "status": "failed",
                "exit_code": 1,
                "raw_tail": _straddling(500, inside, head=False),
            },
        ],
        lambda _plane, outcome: outcome[1][-500:],
        500,
    ),
}


@pytest.mark.parametrize("inside", _INSIDE)
@pytest.mark.parametrize("cut", sorted(_CUTS))
def test_what_a_turn_quotes_is_masked_before_it_is_cut(cut, inside):
    """A cut inside a value keeps as many characters as before, and none of the value."""
    frames, kept_by, limit = _CUTS[cut]
    plane = RecordPlane()
    control = _masking_control(plane)
    try:
        outcome = turn_stream._stream_shared_agent_turn(
            supervisor=_Supervisor(frames(inside)),
            job=_JOB,
            control=control,
            heart=SimpleNamespace(cancel_requested=False, lease_lost=False),
            lease_token="lease",
            timeout_s=30,
        )
    finally:
        control.close()

    kept = kept_by(plane, outcome)
    assert len(kept) == limit
    assert held_pieces(kept) == []
    _code, tail, tool_errors, _result, reported = outcome
    assert (
        held_pieces("\n".join([tail, *tool_errors, reported or "", json.dumps(plane.uploads())]))
        == []
    )


@pytest.mark.parametrize("inside", _INSIDE)
def test_a_broken_turn_stream_reports_its_error_masked_before_it_is_cut(inside):
    def frames():
        yield from ()
        raise RuntimeError(_straddling(1000, inside))

    control = _masking_control(RecordPlane())
    try:
        with pytest.raises(SandboxManagerError) as caught:
            turn_stream._stream_shared_agent_turn(
                supervisor=_Supervisor(frames()),
                job=_JOB,
                control=control,
                heart=SimpleNamespace(cancel_requested=False, lease_lost=False),
                lease_token="lease",
                timeout_s=30,
            )
    finally:
        control.close()

    assert len(str(caught.value)) == 1000
    assert held_pieces(str(caught.value)) == []


@pytest.mark.parametrize("inside", _INSIDE)
def test_a_released_activations_reason_is_masked_before_it_is_cut(inside):
    """The control plane refuses a longer reason, so the client cuts it, once masked."""
    plane = RecordPlane()
    control = _masking_control(plane)
    try:
        control.abandon_chat_sandbox(
            sandbox_generation=1,
            activation_generation=3,
            lost=True,
            detail=_straddling(ABANDON_DETAIL_MAX_CHARS, inside),
            idle_timeout_seconds=30.0,
        )
    finally:
        control.close()

    ((_endpoint, body),) = plane.requests
    assert len(body["detail"]) == ABANDON_DETAIL_MAX_CHARS
    assert held_pieces(body["detail"]) == []


@pytest.mark.parametrize("inside", _INSIDE)
def test_a_failed_attempt_reports_its_reason_masked_before_it_is_cut(monkeypatch, inside):
    def configure(control, _supervisor, _finish):
        control.redactor = SecretRedactor({"API_KEY": STRADDLED})
        control.suspend_terminals.side_effect = SourceRefused(_straddling(1000, inside))

    result, control, _supervisor, finish = _run_shared_boundary_case(
        monkeypatch, 0, None, "claude-code", configure=configure
    )

    assert result == 2
    state, detail = finish.call_args.args[:2]
    assert state == "failed"
    assert len(detail) == 1000
    assert held_pieces(detail) == []
    reported = [call.args[0].payload for call in control.append_event.call_args_list]
    assert {"text": detail} in reported


def test_late_fenced_hint_after_last_frame_does_not_block_turn(monkeypatch):
    """The authoritative settlement fence, not a loop check, handles a late 409."""
    entered = threading.Event()
    release = threading.Event()
    finished = threading.Event()
    relays = []
    relay_type = question_change_signals.QuestionHintRelay

    class DelayedControl(_Control):
        def report_question_change(self):
            entered.set()
            try:
                assert release.wait(60)
                raise LeaseLost("fenced after final frame")
            finally:
                finished.set()

    def make_relay(control):
        relay = relay_type(control)
        relays.append(relay)
        return relay

    monkeypatch.setattr(question_change_signals, "QuestionHintRelay", make_relay)
    supervisor = _Supervisor(
        [
            {"kind": "question_changed"},
            {"kind": "result", "status": "completed", "exit_code": 0},
        ]
    )
    try:
        outcome = turn_stream._stream_shared_agent_turn(
            supervisor=supervisor,
            job=_JOB,
            control=DelayedControl(),
            heart=SimpleNamespace(cancel_requested=False, lease_lost=False),
            lease_token="lease",
            timeout_s=30,
        )
        assert entered.wait(30)
        assert outcome[0] == 0
        assert supervisor.stream.closed
        assert not relays[0].lease_lost
    finally:
        release.set()
    assert finished.wait(2)
    for _ in range(200):
        if relays[0].lease_lost:
            break
        threading.Event().wait(0.01)
    assert relays[0].lease_lost


def test_relay_construction_failure_closes_stream(monkeypatch):
    def fail(_control):
        raise RuntimeError("relay setup failed")

    monkeypatch.setattr(question_change_signals, "QuestionHintRelay", fail)
    supervisor = _Supervisor()
    with pytest.raises(RuntimeError, match="relay setup failed"):
        turn_stream._stream_shared_agent_turn(
            supervisor=supervisor,
            job=_JOB,
            control=_Control(),
            heart=SimpleNamespace(cancel_requested=False, lease_lost=False),
            lease_token="lease",
            timeout_s=30,
        )
    assert supervisor.stream.closed


def test_a_call_stopped_on_purpose_is_not_counted_as_a_failed_one():
    """The owner's Stop cancels the running call: only the call that failed counts."""
    supervisor = _Supervisor(
        [
            {
                "kind": "event",
                "event_type": "tool_result",
                "payload": {"tool_use_id": "a", "is_error": True, "content": "exit 1"},
            },
            {
                "kind": "event",
                "event_type": "tool_result",
                "payload": {
                    "tool_use_id": "b",
                    "is_error": True,
                    "content": "[Request interrupted by user for tool use]",
                    "native_tool_status": "cancelled",
                },
            },
            {
                "kind": "event",
                "event_type": "tool_result",
                "payload": {
                    "tool_use_id": "c",
                    "is_error": True,
                    "content": "<tool_use_error>No changes to make: old_string and new_string "
                    "are exactly the same.</tool_use_error>",
                    "native_tool_status": "skipped",
                },
            },
            {"kind": "result", "status": "completed", "exit_code": 0},
        ]
    )
    control = _Control()

    _code, _tail, tool_errors, _result, _reported = turn_stream._stream_shared_agent_turn(
        supervisor=supervisor,
        job=_JOB,
        control=control,
        heart=SimpleNamespace(cancel_requested=False, lease_lost=False),
        lease_token="lease",
        timeout_s=30,
    )

    assert tool_errors == ["exit 1"]
    assert ("error", {"detail": "1 tool call failed", "first": "exit 1"}) in control.events


@pytest.mark.parametrize(
    ("event", "news"),
    [
        (("lifecycle", {"phase": SESSION_TITLE, "title": "Rattles"}), {"session_title": "Rattles"}),
        (
            ("lifecycle", {"phase": MODELS_LISTED, "runtime": "codex", "models": ["m"], "more": 1}),
            {"listed_models": {"runtime": "codex", "models": ["m"]}},
        ),
        (("lifecycle", {"phase": SESSION_TITLE, "title": 7}), None),
        (("lifecycle", {"phase": MODELS_LISTED, "runtime": "codex", "models": "m"}), None),
        # What the agent says in any other event is for the log alone.
        (("message", {"phase": SESSION_TITLE, "title": "Rattles"}), None),
        (("lifecycle", {"phase": "turn_started", "prompt_delivered": True}), None),
    ],
)
def test_an_agent_is_acted_on_only_for_its_sessions_name_and_its_models(event, news):
    assert turn_stream._agents_news(NormalizedEvent(*event)) == news
