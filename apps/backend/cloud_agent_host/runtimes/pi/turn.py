"""When one pi turn is over, by what pi reports about itself."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from cloud_agent_host.cli_events.harness_event import HarnessEvent
from cloud_agent_host.cli_events.normalized_event import (
    ERROR,
    LIFECYCLE,
    RAW,
    cut_by_runner,
    one_of,
    raw_payload,
)
from cloud_agent_host.cli_events.unreadable_fields import OPTIONAL_FLAG, OPTIONAL_TEXT, require
from cloud_agent_host.drivers import JsonResidentTurn
from cloud_agent_host.runtimes import PiRuntime

if TYPE_CHECKING:
    from cloud_agent_host.container.sandbox import SandboxProcess
    from cloud_agent_host.runtimes.pi.session import PiRpcSession

#: How long pi may take to end a turn it was told to stop. A run, a tool or a retry's wait
#: ends at once; 0.73.1 finishes a compaction first, and both versions a plugin's command.
PI_STOP_S = 10.0
#: How long pi may take to say whether it is idle, which it does within milliseconds.
PI_ANSWER_S = 30.0
#: The same while pi works: a plugin's code can keep the whole process busy. Also how long pi
#: may say that it is idle in a run whose end has not come, which a slow plugin holds back.
PI_BUSY_S = 10 * 60.0
#: How long pi may be silent, whatever it does, before the turn asks for its state.
PI_SILENCE_S = 60.0
#: The same once pi should have begun its next run. It takes 0.1 seconds.
PI_RESUME_S = 1.0
#: How much later the turn asks again when pi is idle though it announced a run. 0.73.1 holds a
#: whole run's lines back while a plugin's handler of its ``agent_start`` works.
PI_HELD_BACK_S = 10.0
#: The same after a prompt without a run. A plugin's command can start one, and 0.73.1 says
#: that it is idle until the handlers of ``before_agent_start`` have returned.
PI_COMMAND_S = 3.0
#: A provider that has failed for this long without one answer fails the turn.
PI_FAILING_S = 5 * 60.0
#: And so does one whose next try is further away than this.
PI_RETRY_WAIT_S = 2 * 60.0
#: What pi writes only while it goes through a run.
_RUN_LINES = ("message_", "turn_", "tool_execution_")


class PiTurn(JsonResidentTurn[PiRuntime]):
    """One prompt, through every run and compaction pi makes of it.

    ``agent_end`` ends one run. What follows it is announced after it (0.73.1), or partly on
    it (``willRetry``, from 0.75.4): pi runs a failed request again, or compacts, and may then
    go on. Only an idle pi has ended the turn, and pi says so in answer to ``get_state``. It
    writes an announcement before it reads the next command, so an answer read with nothing
    announced ahead of it is the end. ``agent_settled`` (1.x) only prompts the question.

    pi can also announce a run and never begin it, without a word. So the turn asks again
    after a silence in every state, and a pi that is idle twice has ended an announced run too.
    """

    def __init__(self, session: PiRpcSession, process: SandboxProcess) -> None:
        super().__init__(session, process)
        self._pi = session
        #: Whether pi took the prompt: until then an idle pi has not begun the turn.
        self._accepted = False
        #: Whether a run has begun whose ``agent_end`` has not been read.
        self._running = False
        #: Whether pi announced that it goes on: a retry, or a compaction under way.
        self._continues = False
        self._compacting = False
        #: The last run's failure, which counts once pi does not run it again.
        self._failure: str | None = None
        self._ran = False
        #: Whether pi's last news was a compaction, after which 0.73.1 runs what is queued.
        self._compacted = False
        #: Whether pi has said that the turn is over.
        self.over = False
        #: The request that tells the model of a Stop, or the question before it whether pi
        #: can. The turn is over once pi has answered, so a process that is ended right after
        #: the turn has saved the note.
        self._note_request: str | None = None
        #: The question that waits for its answer; pi's next news makes it void.
        self._state_request: str | None = None
        self._state_no = 0
        self._asked_at = 0.0
        #: Whether it was asked after a silence, and when the next silence is long enough.
        self._after_silence = False
        self._ask_at = time.monotonic() + PI_SILENCE_S
        #: Since when pi has said that it is idle in a run, or though it announced one.
        self._idle_since: float | None = None
        #: When the provider's present run of failures began.
        self._failing_since: float | None = None
        #: Why the host ended the turn, and when a stopped turn has to be over.
        self._gave_up: str | None = None
        self._over_by: float | None = None

    # -- what the turn waits for ---------------------------------------------

    def deadline(self) -> float | None:
        """When the host ends the turn itself, on the monotonic clock, if nothing else does."""
        if self._cancelled or self._gave_up is not None:
            if self._over_by is None:
                self._over_by = time.monotonic() + PI_STOP_S
            return self._over_by
        return None if self._state_request is None else self._asked_at + self._patience()

    def _patience(self) -> float:
        working = not self._accepted or self._running or self._compacting
        return PI_BUSY_S if working else PI_ANSWER_S

    def ask(self, *, after_silence: bool = False) -> None:
        """Ask pi whether it is idle."""
        self._state_no += 1
        self._asked_at = time.monotonic()
        self._after_silence = after_silence
        self._state_request = f"idle-{self.protocol_turn_id}-{self._state_no}"
        self._pi.ask_state(self, self._state_request)

    def ask_after_silence(self) -> None:
        """Ask if pi has been silent for longer than what it was doing explains."""
        if self._state_request is None and time.monotonic() >= self._ask_at:
            self.ask(after_silence=True)

    def is_state(self, value: dict[str, Any]) -> bool:
        """Whether ``value`` answers a question of this turn; an earlier turn's do not.

        So does the answer to the note of a Stop, with which a stopped turn ends.
        """
        request_id = str(value.get("id"))
        asked = request_id.startswith(f"idle-{self.protocol_turn_id}-")
        return asked or request_id == self._note_request

    def _news(self, silence: float | None = None) -> None:
        """Note what pi does next, which can take ``silence`` seconds without a word."""
        self._state_request = None
        self._idle_since = None
        self._ask_at = time.monotonic() + (PI_SILENCE_S if silence is None else silence)

    # -- pi's lines ----------------------------------------------------------

    def observe(self, value: dict[str, Any]) -> bool:
        """Follow one line of pi's; whether it says that the turn is over."""
        kind = value.get("type")
        if kind == "response":
            return self._read_response(value)
        if one_of(kind, {"agent_start", "message_end", "agent_end"}):
            self._read_run(value)
        elif isinstance(kind, str) and kind.startswith(_RUN_LINES):
            self._news()
        else:
            self._read_between_runs(value)
        return False

    def _read_run(self, value: dict[str, Any]) -> None:
        """Follow a run: its start, the messages pi saves, and its end."""
        kind = value["type"]
        self._news()
        if kind == "agent_start":
            self._running, self._continues, self._compacted = True, False, False
            if self._cancelled or self._gave_up is not None:
                # It began between two waits, where pi had nothing to abort.
                self._pi.send_abort(self)
        elif kind == "message_end":
            message = value.get("message")
            if isinstance(message, dict) and message.get("role") == "assistant":
                self._pi.saved = True
        else:
            require(value, "willRetry", *OPTIONAL_FLAG)
            self._running, self._ran = False, True
            self._failure = self._runtime.agent_error(value)
            self._goes_on(value.get("willRetry") is True)

    def _read_between_runs(self, value: dict[str, Any]) -> None:
        """Follow what pi does once a run has ended: a retry's wait, or a compaction."""
        kind = value.get("type")
        if kind == "auto_retry_start":
            self._goes_on(True, silence=_seconds(value.get("delayMs")) + PI_RESUME_S)
            self._limit_retries(value)
        elif kind == "auto_retry_end" and value.get("success") is True:
            self._failing_since = None
        elif kind == "auto_retry_end":
            self._goes_on(False)
        elif kind == "compaction_start":
            self._compacting = True
            self._goes_on(True)
        elif kind == "compaction_end":
            self._compacting, self._compacted = False, True
            # 0.73.1 cannot run a finished answer again, and does not say that it tried.
            self._goes_on(value.get("willRetry") is True, silence=PI_RESUME_S)
        elif kind == "agent_settled":
            self._running = False
            self._goes_on(False)

    def _goes_on(self, continues: bool, *, silence: float | None = None) -> None:
        self._news(silence)
        self._continues = continues
        if not continues:
            self.ask()

    def _read_response(self, value: dict[str, Any]) -> bool:
        require(value, "success", *OPTIONAL_FLAG)
        if value.get("success") is not None:
            require(value, "id", *OPTIONAL_TEXT)  # Null as for ACP: it names none.
        data = value.get("data")
        if value.get("id") == self.protocol_turn_id and value.get("success") is True:
            self._accepted = True
            self._news()
            # 1.x says what became of the prompt. 0.73.1 only says that it is in hand, for a
            # command that a plugin has handled too.
            if isinstance(data, dict) and data.get("disposition") == "started":
                self._running = True
            else:
                self.ask()
            return False
        if self._note_request is not None:
            return self._read_note(value)
        if self._state_request is None or value.get("id") != self._state_request:
            return False
        if value.get("success") is not True:
            return False
        require(value, "data", dict)
        over = self._read_state(value["data"])
        # Without a run, a plugin took the prompt, and the model never sees it.
        asked = self._ran or self._running
        if over and self._cancelled and asked:
            self._note_request = self._pi.ask_commands(self)
            return False
        self.over = over
        return over

    def _read_note(self, value: dict[str, Any]) -> bool:
        """Follow the note of a Stop; whether nothing is left to do."""
        if value.get("id") != self._note_request:
            return False
        if value.get("command") == "get_commands" and self._pi.has_bridge_command(value):
            self._note_request = self._pi.note_stop(self)
            return False
        self.over = True
        return True

    def _read_state(self, state: dict[str, Any]) -> bool:
        """Whether pi's state, with nothing announced since the question, ends the turn."""
        require(state, "isStreaming", bool)
        require(state, "isCompacting", bool)
        now = time.monotonic()
        self._state_request = None
        stopped = self._cancelled or self._gave_up is not None
        self._ask_at = now + (PI_RESUME_S if stopped else PI_SILENCE_S)
        if state["isStreaming"] or state["isCompacting"]:
            self._idle_since = None
            if state["isStreaming"] and (not self._ran or self._after_silence):
                self._running = True  # Its ``agent_start`` is still to come.
            return False
        if not self._accepted:
            return False  # A plugin's command, which pi does not count as work.
        if self._running:
            self._idle_since = self._idle_since or now
            if now - self._idle_since < PI_BUSY_S:
                return False
            self._failure = "pi ended its run without saying how"
            return True
        if self._after_silence and self._continues and not stopped and self._idle_since is None:
            self._idle_since, self._ask_at = now, now + PI_HELD_BACK_S
            return False
        if self._after_silence:
            return True
        if self._continues:
            return False
        if self._compacted and state.get("pendingMessageCount"):
            self._ask_at = now + PI_RESUME_S  # A run begins a moment after this, unannounced.
            return False
        if not self._ran:
            self._ask_at = now + PI_COMMAND_S
            return False
        return True

    def _limit_retries(self, value: dict[str, Any]) -> None:
        """End the retries of a provider that has failed too long, or asks for too long a wait."""
        now = time.monotonic()
        self._failing_since = self._failing_since or now
        too_far = _seconds(value.get("delayMs")) > PI_RETRY_WAIT_S
        if self._gave_up is None and (too_far or now - self._failing_since >= PI_FAILING_S):
            message = value.get("errorMessage")
            self._gave_up = self._failure or str(message or "the model provider keeps failing")
            self._pi.send_abort(self)

    # -- the end -------------------------------------------------------------

    @property
    def problem(self) -> str | None:
        """What failed the turn, once it is over; ``None`` if nothing did."""
        return self._failure if self._gave_up is None else self._gave_up

    def ending_event(self, line: str) -> HarnessEvent:
        """The event of the turn's end, which ``line`` proves."""
        if self.problem is None:
            return HarnessEvent(LIFECYCLE, {"phase": "result"}, raw_line=line)
        payload = cut_by_runner({"text": self.problem}, text=4000)
        return HarnessEvent(ERROR, payload, raw_line=line)

    def overdue_event(self) -> HarnessEvent:
        """What became of a pi that did not end the turn by :meth:`deadline`."""
        what = (
            f"did not stop within {PI_STOP_S:.0f} seconds"
            if self._over_by is not None
            else f"did not say within {self._patience():.0f} seconds whether it is idle"
        )
        then = (
            "the next message continues the session pi saved"
            if self._pi.saved
            else "it had saved no session that a next message could continue"
        )
        text = f"pi {what}. Its process ends; {then}."
        return HarnessEvent(RAW, raw_payload(text, reason="retired"))

    def expire(self) -> None:
        """The deadline has passed. Work that pi had not finished has failed."""
        if self._over_by is None and self._patience() == PI_BUSY_S:
            self._failure = "pi stopped responding"


def _seconds(milliseconds: Any) -> float:
    """A wait that pi reports, at most a day; 0 if it is none."""
    if not isinstance(milliseconds, int | float) or not milliseconds > 0:
        return 0.0
    return min(milliseconds, 86_400_000) / 1000
