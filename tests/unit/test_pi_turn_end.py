"""pi's turn ends once, when pi says it is idle, or when the host stops waiting for it.

Each script is what pi 0.73.1 or 1.2.0 printed for the same case, less the lines that no code
here reads. ``PiProcess`` answers ``get_state`` after them, as both do.
"""

from __future__ import annotations

import json
import queue
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest
from tests.support.pi_process import PiProcess, pi_answer
from tests.unit.test_live_sessions import _protocol_context

from cloud_agent_host.drivers import DriverError, TurnInput
from cloud_agent_host.runtimes.live import get_driver
from cloud_agent_host.runtimes.pi import session as pi_session, turn as pi_turn
from cloud_agent_host.runtimes.pi.fork_point import TURNS_COMMAND

_START = {"type": "agent_start"}


def _said(text: str) -> list[dict[str, Any]]:
    """One answer's block and message."""
    block = {"type": "text_end", "contentIndex": 0, "content": text}
    return [
        {"type": "message_update", "assistantMessageEvent": block},
        {"type": "message_end", "message": {"role": "assistant", "stopReason": "stop"}},
    ]


def _failed(error: str) -> dict[str, Any]:
    return {"role": "assistant", "stopReason": "error", "errorMessage": error}


def _end(*messages: dict[str, Any], **fields: Any) -> dict[str, Any]:
    return {"type": "agent_end", "messages": list(messages), **fields}


def _retry(attempt: int = 1, delay_ms: float = 2000, error: str = "500: busy") -> dict[str, Any]:
    return {
        "type": "auto_retry_start",
        "attempt": attempt,
        "maxAttempts": 3,
        "delayMs": delay_ms,
        "errorMessage": error,
    }


def _compaction_end(*, will_retry: bool, reason: str = "threshold") -> dict[str, Any]:
    result = {"summary": "So far.", "tokensBefore": 120000}
    return {
        "type": "compaction_end",
        "reason": reason,
        "result": result,
        "aborted": False,
        "willRetry": will_retry,
    }


_ANSWERED = {"role": "assistant", "stopReason": "stop"}
_COMPACTS = {"type": "compaction_start", "reason": "threshold"}
_SETTLED = {"type": "agent_settled", "aborted": False}


def _turned_clock(monkeypatch: Any) -> SimpleNamespace:
    """The clock of the host's turns from here on: ``now`` moves only when it is moved."""
    clock = SimpleNamespace(now=time.monotonic())
    clock.monotonic = lambda: clock.now
    monkeypatch.setattr(pi_turn, "time", clock)
    monkeypatch.setattr(pi_session, "time", clock)
    return clock


class _Pi:
    """A pi session with one turn at a time, read on a thread of its own."""

    def __init__(self, tmp_path: Any, process: PiProcess | None = None) -> None:
        self.process = process or PiProcess()
        context, _spawned = _protocol_context(self.process, tmp_path)
        self.session = get_driver("pi").launch_live(context)
        self.start()

    def start(self, prompt: str = "go") -> None:
        """Send the next prompt, and read its turn."""
        self.turn = self.session.start_turn(TurnInput(prompt=prompt, model="m"))
        self.events: list[Any] = []
        self.error: Exception | None = None
        self._reader = threading.Thread(target=self._read, args=(self.turn,), daemon=True)
        self._reader.start()

    def _read(self, turn: Any) -> None:
        try:
            for event in turn.iter_events():
                self.events.append(event)
        except Exception as exc:
            self.error = exc

    def accept(self, *records: dict[str, Any], **data: Any) -> None:
        """Take the prompt, and write what pi writes next."""
        self.process.say(pi_answer("prompt", self.turn.protocol_turn_id, **data), *records)

    def asked(self, times: int) -> None:
        """Wait until the turn has asked for pi's state ``times`` times."""
        self.until(lambda: len(self.process.sent_of("get_state")) > times)

    def until(self, reached: Any) -> None:
        deadline = time.monotonic() + 10
        while not reached():
            assert time.monotonic() < deadline, self.of_type("lifecycle")
            time.sleep(0.005)

    def goes_on(self) -> None:
        """The turn has not ended by the lines written so far."""
        self._reader.join(0.1)
        assert self._reader.is_alive()

    def let_silence_pass(self, monkeypatch: Any) -> None:
        """From here on, time passes only while the turn waits for a pi that has written no more.

        Such a wait is over at once. What pi has written is never late, however slow the machine.
        """
        clock = _turned_clock(monkeypatch)
        stdout = self.session._stdout
        read = stdout.get

        def next_line(timeout: float) -> str | None:
            while True:
                delivered = self.process.delivered  # Before the look, or a line could slip past.
                try:
                    return read(0 if delivered else 0.01)
                except queue.Empty:
                    if delivered:
                        clock.now += timeout
                        raise

        monkeypatch.setattr(stdout, "get", next_line)
        monkeypatch.setattr(pi_session, "_POLL_S", 0.5)

    def ended(self) -> Any:
        """The result of the turn, once it is over."""
        self._reader.join(10)
        assert not self._reader.is_alive(), "the turn did not end"
        if self.error is not None:
            raise self.error
        return self.turn.wait()

    def of_type(self, event_type: str) -> list[dict[str, Any]]:
        return [event.payload for event in self.events if event.event_type == event_type]


@pytest.fixture
def pi(tmp_path, monkeypatch):
    monkeypatch.setattr(pi_session, "_POLL_S", 0.02)
    monkeypatch.setattr(pi_turn, "PI_COMMAND_S", 0.05)
    # No turn here ends by this silence unless its test says so.
    monkeypatch.setattr(pi_turn, "PI_RESUME_S", 60.0)
    started = _Pi(tmp_path)
    yield started
    started.session.close()


@pytest.mark.parametrize(
    "between",
    [
        pytest.param([_end(_failed("500: busy")), _retry()], id="0.73.1-failed-request"),
        pytest.param(
            [_end(_failed("500: busy"), willRetry=True), _retry()], id="1.2.0-failed-request"
        ),
        pytest.param(
            [
                _end(_failed("maximum context length")),
                _COMPACTS,
                _compaction_end(will_retry=True, reason="overflow"),
            ],
            id="0.73.1-full-context",
        ),
        pytest.param(
            [
                _end(_failed("maximum context length"), willRetry=False),
                {"type": "entry_appended"},
                _COMPACTS,
                _compaction_end(will_retry=True, reason="overflow"),
            ],
            id="1.2.0-full-context",
        ),
    ],
)
def test_the_turn_is_the_run_that_answered(pi, between):
    pi.accept(_START, *between)
    pi.goes_on()
    pi.process.say(_START, *_said("the answer"), _end(_ANSWERED))

    result = pi.ended()

    assert (result.status, result.final_output) == ("completed", "the answer")
    assert result.native_turn_settled
    assert pi.of_type("error") == []
    assert [row for row in pi.of_type("lifecycle") if row["phase"] == "result"] == [
        {"phase": "result"}
    ]


def test_the_next_message_waits_for_the_compaction_after_an_answer(pi):
    pi.accept(_START, *_said("first"), _end(_ANSWERED), _COMPACTS)
    pi.goes_on()
    pi.process.say(_compaction_end(will_retry=False), _SETTLED)
    assert pi.ended().final_output == "first"

    pi.start()
    # What the turn before was still to hear is not this turn's.
    pi.process.say(pi_answer("get_state", "idle-prompt-2-9", **pi.process.state))
    pi.accept(_START, disposition="started")
    pi.goes_on()
    pi.process.say(*_said("second"), _end(_ANSWERED))
    assert pi.ended().final_output == "second"


@pytest.mark.parametrize("other", ["idle-prompt-1-1", "idle-prompt-21-1"])
def test_another_turns_answer_is_not_shown_as_the_end(tmp_path, other):
    """Also when the turn has ended by the time that its lines are made into events."""
    process = PiProcess()
    context, _spawned = _protocol_context(process, tmp_path)
    session = get_driver("pi").launch_live(context)
    turn = session.start_turn(TurnInput(prompt="go", model="m"))
    assert turn.protocol_turn_id == "prompt-2"
    process.say(
        pi_answer("prompt", "prompt-2", disposition="started"),
        _START,
        *_said("the answer"),
        pi_answer("get_state", other, **process.state),
        _end(_ANSWERED),
    )

    lines = list(turn.raw_lines())
    shown = [(event, line) for line in lines for event in turn.events_for_line(line)]
    session.close()

    assert any(json.loads(line).get("id") == other for line in lines)
    ends = [line for event, line in shown if event.payload.get("phase") == "result"]
    assert [json.loads(line)["id"] for line in ends] == ["idle-prompt-2-1"]


def test_a_run_pi_reports_as_going_on_is_waited_for(pi):
    """1.2.0 stays busy after ``agent_end`` until ``agent_settled``."""
    pi.process.state["isStreaming"] = True
    pi.accept(_START, *_said("one"), _end(_ANSWERED, willRetry=False), disposition="started")
    pi.asked(1)
    pi.goes_on()
    pi.process.state["isStreaming"] = False
    pi.process.say(_SETTLED)
    assert pi.ended().final_output == "one"


def test_a_message_queued_through_a_compaction_is_answered_in_the_turn(pi):
    """0.73.1 runs what an extension queued a moment after the compaction, unannounced."""
    pi.process.state["pendingMessageCount"] = 1
    pi.accept(_START, *_said("one"), _end(_ANSWERED), _COMPACTS, _compaction_end(will_retry=False))
    pi.asked(3)
    pi.goes_on()
    pi.process.state["pendingMessageCount"] = 0
    pi.process.say(_START, *_said("two"), _end(_ANSWERED))
    assert pi.ended().final_output == "one\n\ntwo"


@pytest.mark.parametrize("data", [{}, {"disposition": "handled"}], ids=["0.73.1", "1.2.0"])
def test_a_command_that_a_plugin_handled_ends_its_turn(pi, data):
    """It runs no agent, so pi only says that it took the prompt."""
    pi.accept(**data)
    result = pi.ended()
    assert (result.status, result.native_turn_settled) == ("completed", True)

    pi.start()
    pi.accept(_START, *_said("next"), _end(_ANSWERED))
    assert pi.ended().final_output == "next"


def test_the_provider_that_keeps_failing_fails_the_turn_with_its_message(pi):
    """0.73.1's third retry failed as well."""
    lines = [_START]
    for attempt in (1, 2, 3):
        lines += [_end(_failed("500: busy")), _retry(attempt), _START]
    exhausted = {"type": "auto_retry_end", "success": False, "attempt": 3}
    pi.accept(*lines, _end(_failed("500: still busy")), exhausted)

    result = pi.ended()

    assert (result.status, result.native_turn_settled) == ("failed", True)
    assert pi.of_type("error") == [{"text": "500: still busy"}]
    retries = [row for row in pi.of_type("lifecycle") if row["phase"] == "api_retry"]
    assert [(row["attempt"], row["max_retries"], row["retry_delay_ms"]) for row in retries] == [
        (1, 3, 2000),
        (2, 3, 2000),
        (3, 3, 2000),
    ]


def _cancelled(pi: _Pi) -> None:
    """pi drops a retry's wait, as both versions do on ``abort``."""
    pi.until(lambda: pi.process.sent_of("abort"))
    pi.process.say({"type": "auto_retry_end", "success": False, "finalError": "Retry cancelled"})


@pytest.mark.parametrize("delay_ms", [120_001, 3_600_000, 10**400], ids=["past", "hour", "huge"])
def test_a_next_try_too_far_away_fails_the_turn_with_the_providers_message(pi, delay_ms):
    pi.accept(_START, _end(_failed("429: in an hour"), willRetry=True), _retry(delay_ms=delay_ms))
    _cancelled(pi)
    result = pi.ended()
    assert (result.status, result.native_turn_settled) == ("failed", True)
    assert pi.of_type("error") == [{"text": "429: in an hour"}]
    assert not pi.session.retire_after_turn


def test_a_provider_that_failed_for_five_minutes_fails_the_turn(pi, monkeypatch):
    clock = _turned_clock(monkeypatch)
    began = clock.now
    failure = [_end(_failed("503: down"), willRetry=True), _retry(delay_ms=60_000)]

    def fails_at(seconds: float) -> int:
        clock.now = began + seconds
        before = len(pi.of_type("lifecycle"))
        pi.process.say(_START, *failure)
        pi.until(lambda: len(pi.of_type("lifecycle")) > before)
        return len(pi.process.sent_of("abort"))

    pi.process.state["isStreaming"] = True  # 1.2.0 says so while it waits, too.
    pi.accept(_START)
    pi.until(lambda: pi.of_type("lifecycle"))
    assert [fails_at(0), fails_at(299)] == [0, 0]
    # An answer in between starts the count again.
    pi.process.say({"type": "auto_retry_end", "success": True})
    assert [fails_at(400), fails_at(699), fails_at(700)] == [0, 0, 1]
    # A run that begins all the same is stopped as well.
    pi.process.say(_START)
    pi.until(lambda: len(pi.process.sent_of("abort")) == 2)
    pi.process.state["isStreaming"] = False
    pi.process.say(_end({"role": "assistant", "stopReason": "aborted"}))

    assert pi.ended().status == "failed"
    assert pi.of_type("error") == [{"text": "503: down"}]


@pytest.mark.parametrize(
    "after",
    [
        pytest.param([{"type": "auto_retry_end", "success": False}], id="0.73.1"),
        pytest.param(
            [{"type": "auto_retry_end", "success": False}, {**_SETTLED, "aborted": True}],
            id="1.2.0",
        ),
    ],
)
def test_stop_ends_a_turn_that_waits_before_a_retry(pi, after):
    """No ``agent_end`` follows."""
    pi.accept(_START, _end(_failed("500: busy"), willRetry=True), _retry())
    pi.goes_on()
    pi.turn.interrupt()
    pi.process.say(*after)
    result = pi.ended()
    assert (result.status, result.native_turn_settled) == ("cancelled", True)
    assert not pi.session.retire_after_turn


def test_a_stopped_turn_ends_once_pi_has_saved_the_note_for_the_model(pi):
    """The host may end the process right after the turn."""
    pi.process.holds_note = True
    pi.accept(_START, _end(_failed("500: busy"), willRetry=True), _retry())
    pi.goes_on()
    pi.turn.interrupt()
    pi.process.say({"type": "auto_retry_end", "success": False})
    pi.until(lambda: len(pi.process.sent_of("prompt")) == 2)
    note = pi.process.sent_of("prompt")[-1]
    assert note["message"] == f"/{TURNS_COMMAND} stopped"
    pi.process.say(pi_answer("get_state", "idle-prompt-2-99", **pi.process.state))
    pi.goes_on()
    pi.process.say(pi_answer("prompt", note["id"]))
    result = pi.ended()
    assert (result.status, result.native_turn_settled) == ("cancelled", True)
    assert not pi.session.retire_after_turn

    # The next turn, which nobody stops, has no such command.
    pi.start()
    pi.accept(_START, *_said("two"), _end(_ANSWERED))
    assert pi.ended().final_output == "two"
    assert len(pi.process.sent_of("prompt")) == 3


def test_a_stop_is_not_noted_with_a_bridge_that_lacks_the_command(tmp_path):
    """The model would be sent the text."""
    process = PiProcess()
    process.command = {**(process.command or {}), "name": "other"}
    pi = _Pi(tmp_path, process)
    pi.accept(_START, *_said("one"))
    pi.goes_on()
    pi.turn.interrupt()
    pi.process.say(_end({"role": "assistant", "stopReason": "aborted"}))
    result = pi.ended()
    pi.session.close()
    assert (result.status, result.native_turn_settled) == ("cancelled", True)
    assert len(process.sent_of("prompt")) == 1


def test_a_stopped_command_of_a_plugin_is_not_noted(pi):
    """It gave the model no message, so the note would stand behind an earlier one."""
    pi.turn.interrupt()
    pi.accept()
    assert pi.ended().status == "cancelled"
    assert len(pi.process.sent_of("prompt")) == 1


def test_a_note_that_pi_does_not_confirm_replaces_the_process(pi, monkeypatch):
    pi.process.holds_note = True
    pi.accept(_START, *_said("one"))
    pi.goes_on()
    pi.turn.interrupt()
    pi.process.say(_end({"role": "assistant", "stopReason": "aborted"}))
    pi.let_silence_pass(monkeypatch)
    result = pi.ended()
    assert (result.status, result.native_turn_settled) == ("cancelled", True)
    assert pi.session.retire_after_turn


def test_a_run_that_ends_while_its_interrupt_is_written_waits_for_the_interrupt(pi):
    entered, release = threading.Event(), threading.Event()

    def full_pipe(line: str) -> None:
        if '"abort"' in line:
            entered.set()
            assert release.wait(60)

    pi.process.before_reading = full_pipe
    pi.accept(_START)
    pi.goes_on()
    stop = threading.Thread(target=pi.turn.interrupt)
    stop.start()
    assert entered.wait(30)
    pi.process.say(*_said("one"), _end(_ANSWERED))
    pi.goes_on()
    release.set()
    stop.join(5)

    result = pi.ended()
    assert (result.status, result.native_turn_settled) == ("cancelled", True)
    assert not pi.process.killed and pi.session.process_alive()
    # The turn's last commands are written before the next prompt, and pi obeys in order.
    pi.start()
    pi.accept(_START, *_said("two"), _end(_ANSWERED))
    assert pi.ended().final_output == "two"


def test_stop_is_repeated_for_a_run_that_began_all_the_same(pi):
    """An abort between a compaction and the run after it finds nothing to end."""
    pi.accept(_START, _end(_failed("full")), _COMPACTS, _compaction_end(will_retry=True))
    pi.goes_on()
    pi.turn.interrupt()
    pi.asked(2)
    pi.goes_on()
    pi.process.say(_START)
    pi.until(lambda: len(pi.process.sent_of("abort")) == 2)
    pi.process.say(_end({"role": "assistant", "stopReason": "aborted"}))
    assert pi.ended().status == "cancelled"


_FINISHED_THEN_COMPACTS = [_START, *_said("answered"), _end(_ANSWERED), _COMPACTS]


@pytest.mark.parametrize(
    ("lines", "mute"),
    [
        pytest.param(_FINISHED_THEN_COMPACTS, False, id="compaction"),
        pytest.param([_START, *_said("answered")], True, id="silent"),
    ],
)
def test_a_pi_that_does_not_obey_stop_ends_with_its_process(pi, monkeypatch, lines, mute):
    """The chat keeps its context: the next message resumes the session pi saved."""
    monkeypatch.setattr(pi_turn, "PI_STOP_S", 0.2)
    pi.process.mute = mute
    pi.accept(*lines)
    pi.until(lambda: pi.of_type("message"))
    pi.turn.interrupt()

    result = pi.ended()

    assert (result.status, result.native_turn_settled) == ("cancelled", True)
    assert pi.session.retire_after_turn
    [notice] = [row for row in pi.of_type("raw") if row.get("reason") == "retired"]
    assert "the next message continues the session pi saved" in notice["text"]


def test_stop_in_the_first_message_of_a_command_that_goes_on_claims_no_saved_session(
    pi, monkeypatch
):
    """pi writes no session file before its first answer, so there is nothing to resume."""
    monkeypatch.setattr(pi_turn, "PI_STOP_S", 0.2)
    pi.turn.interrupt()
    result = pi.ended()
    assert (result.status, result.native_turn_settled) == ("cancelled", False)
    assert not pi.session.retire_after_turn


@pytest.mark.parametrize(("messages", "kept"), [(0, False), (2, True)])
def test_a_resumed_session_is_kept_after_a_kill_only_if_it_holds_messages(
    tmp_path, monkeypatch, messages, kept
):
    """A chat of plugin commands alone is resumed too, and its session holds nothing yet."""
    monkeypatch.setattr(pi_session, "_POLL_S", 0.02)
    monkeypatch.setattr(pi_turn, "PI_STOP_S", 0.2)
    process = PiProcess()
    process.state["messageCount"] = messages
    context, _spawned = _protocol_context(process, tmp_path)
    session = get_driver("pi").launch_resident_live(context, session_id="pi-a")
    turn = session.start_turn(TurnInput(prompt="go", model="m"))
    process.mute = True
    turn.interrupt()

    notices = [event.payload.get("text") for event in turn.iter_events()]

    result = turn.wait()
    session.close()
    assert (result.status, result.native_turn_settled) == ("cancelled", kept)
    said = "the next message continues the session pi saved"
    assert any(said in str(text) for text in notices) == kept


def test_a_command_that_ends_soon_after_stop_keeps_the_process(pi):
    pi.turn.interrupt()
    pi.asked(1)
    pi.goes_on()
    pi.accept()
    result = pi.ended()
    assert (result.status, result.native_turn_settled) == ("cancelled", True)
    assert not pi.session.retire_after_turn


def test_a_state_pi_never_reports_does_not_hold_the_finished_turn(pi, monkeypatch):
    pi.process.mute = True
    pi.accept(_START, *_said("the answer"), _end(_ANSWERED))
    pi.let_silence_pass(monkeypatch)
    result = pi.ended()
    assert (result.status, result.final_output) == ("completed", "the answer")
    assert result.native_turn_settled and pi.session.retire_after_turn


def test_a_late_answer_does_not_end_a_run_that_goes_on(pi, monkeypatch):
    clock = _turned_clock(monkeypatch)
    pi.process.mute = True
    pi.accept(_START)
    pi.goes_on()
    clock.now += pi_turn.PI_ANSWER_S + 1
    pi.goes_on()
    pi.process.say(pi_answer("get_state", "idle-prompt-2-1", **pi.process.state))
    pi.goes_on()
    pi.process.mute = False
    pi.process.say(*_said("the answer"), _end(_ANSWERED))
    assert pi.ended().final_output == "the answer"
    assert not pi.session.retire_after_turn


def test_closing_the_session_ends_a_turn_that_waits(pi):
    pi.accept(_START)
    pi.goes_on()
    pi.session.close()
    with pytest.raises(DriverError, match="exited unexpectedly"):
        pi.ended()


_REPEATS = [_COMPACTS, _compaction_end(will_retry=True, reason="overflow")]
_COMPLETE = [_START, *_said("the answer"), _end(_ANSWERED)]


def test_an_answer_that_pi_cannot_run_again_ends_the_turn(pi, monkeypatch):
    """0.73.1 compacts after an answer that filled the context, and announces a new run.

    It cannot go on from a finished answer, and says nothing about it.
    """
    monkeypatch.setattr(pi_turn, "PI_RESUME_S", 0.1)
    monkeypatch.setattr(pi_turn, "PI_HELD_BACK_S", 0.1)
    pi.accept(*_COMPLETE, *_REPEATS)

    result = pi.ended()

    assert (result.status, result.final_output) == ("completed", "the answer")
    assert result.native_turn_settled and not pi.session.retire_after_turn
    pi.start()
    pi.accept(_START, *_said("next"), _end(_ANSWERED))
    assert pi.ended().final_output == "next"


def test_an_announced_run_that_pi_has_begun_is_waited_for(pi, monkeypatch):
    """A slow plugin holds its ``agent_start`` back, and pi says that it is busy."""
    monkeypatch.setattr(pi_turn, "PI_RESUME_S", 0.05)
    pi.process.state["isStreaming"] = True
    pi.accept(_START, _end(_failed("full")), *_REPEATS)
    pi.asked(2)
    pi.goes_on()
    pi.process.state["isStreaming"] = False
    pi.process.say(*_COMPLETE)
    assert pi.ended().final_output == "the answer"


@pytest.mark.parametrize(
    "announced",
    [
        pytest.param([_end(_failed("full")), *_REPEATS], id="compaction"),
        pytest.param([_end(_failed("500: busy")), _retry(delay_ms=50)], id="retry"),
    ],
)
def test_an_announced_run_that_a_plugin_holds_back_is_waited_for(pi, monkeypatch, announced):
    """0.73.1 is idle again before it writes the ``agent_start`` a slow handler keeps."""
    monkeypatch.setattr(pi_turn, "PI_RESUME_S", 0.05)
    pi.accept(_START, *announced)
    pi.until(lambda: pi.turn._idle_since is not None)
    pi.goes_on()
    pi.process.say(*_COMPLETE)
    result = pi.ended()
    assert (result.status, result.final_output) == ("completed", "the answer")
    assert pi.of_type("error") == []


def test_stop_after_a_compaction_ends_an_idle_pi_without_its_process(pi, monkeypatch):
    pi.accept(*_COMPLETE, *_REPEATS)
    pi.until(lambda: [row for row in pi.of_type("lifecycle") if "compact" in row["phase"]])
    pi.goes_on()
    monkeypatch.setattr(pi_turn, "PI_RESUME_S", 0.1)
    pi.turn.interrupt()
    result = pi.ended()
    assert (result.status, result.native_turn_settled) == ("cancelled", True)
    assert not pi.session.retire_after_turn


def test_a_run_that_a_command_starts_belongs_to_its_turn(pi, monkeypatch):
    """0.73.1 says that it is idle while a slow plugin holds the run back."""
    monkeypatch.setattr(pi_turn, "PI_COMMAND_S", 30.0)
    pi.accept()
    pi.asked(1)
    pi.goes_on()
    pi.process.say(*_COMPLETE)
    assert pi.ended().final_output == "the answer"


_BUSY = "pi stopped responding"
_LOST = "pi ended its run without saying how"


@pytest.mark.parametrize(
    ("lines", "idle_error", "mute_error"),
    [
        pytest.param([], None, None, id="prompt-taken"),
        pytest.param([_START], _LOST, _BUSY, id="run"),
        pytest.param([_START, *_said("the answer")], _LOST, _BUSY, id="message"),
        pytest.param(_COMPLETE, None, None, id="run-ended"),
        pytest.param(
            [_START, _end(_failed("503: down"), willRetry=True)],
            "503: down",
            "503: down",
            id="retry-to-come",
        ),
        pytest.param(
            [_START, _end(_failed("503: down")), _retry(delay_ms=50)],
            "503: down",
            "503: down",
            id="retry",
        ),
        pytest.param([*_COMPLETE, _COMPACTS], None, _BUSY, id="compaction"),
        pytest.param([*_COMPLETE, *_REPEATS], None, None, id="compacted-run-to-come"),
        pytest.param(
            [*_COMPLETE, _COMPACTS, _compaction_end(will_retry=False)], None, None, id="compacted"
        ),
        pytest.param([*_COMPLETE, _SETTLED], None, None, id="settled"),
    ],
)
@pytest.mark.parametrize("mute", [False, True], ids=["idle", "mute"])
def test_no_state_waits_for_ever_for_a_pi_that_says_nothing_more(
    pi, monkeypatch, lines, idle_error, mute_error, mute
):
    pi.process.state["pendingMessageCount"] = 1
    pi.process.mute = mute
    # What a plugin shows is no news of the turn.
    pi.accept(*lines, {"type": "extension_ui_request", "id": "u", "method": "setStatus"})
    pi.let_silence_pass(monkeypatch)

    result = pi.ended()

    error = mute_error if mute else idle_error
    assert result.status == ("completed" if error is None else "failed")
    assert pi.of_type("error") == ([] if error is None else [{"text": error}])
    saved = any(line["type"] == "message_end" for line in lines)
    assert pi.session.retire_after_turn == (mute and saved)


def test_a_command_that_goes_on_is_asked_about_and_left_alone(pi, monkeypatch):
    """pi does not count it as work: only that it answers shows that it is alive."""
    pi.accept()
    pi.ended()
    pi.start()
    pi.let_silence_pass(monkeypatch)
    pi.asked(12)
    pi.goes_on()
    pi.process.mute = True
    result = pi.ended()
    assert (result.status, result.native_turn_settled) == ("failed", False)
    assert pi.of_type("error") == [{"text": _BUSY}]


def test_an_answer_that_was_there_in_time_counts_though_it_is_read_late(pi, monkeypatch):
    clock = _turned_clock(monkeypatch)
    write_line = pi.process.write_line

    def keep_the_reader(text: str) -> None:
        write_line(text)
        pi.until(lambda: pi.process.delivered)
        clock.now += pi_turn.PI_ANSWER_S + 1

    monkeypatch.setattr(pi.session, "_write_from", lambda _turn, x: keep_the_reader(json.dumps(x)))
    pi.accept(*_COMPLETE, disposition="started")
    assert pi.ended().final_output == "the answer"
    assert not pi.session.retire_after_turn


def test_a_pi_that_goes_on_writing_does_not_put_the_end_off(pi, monkeypatch):
    monkeypatch.setattr(pi_turn, "PI_STOP_S", 0.2)
    pi.process.mute = True
    pi.accept(_START)
    pi.goes_on()
    pi.turn.interrupt()
    over = threading.Event()

    def write() -> None:
        while not over.wait(0.0005):
            pi.process.say({"type": "turn_start"})

    writer = threading.Thread(target=write, daemon=True)
    writer.start()
    try:
        assert pi.ended().status == "cancelled"
    finally:
        over.set()
        writer.join(5)
