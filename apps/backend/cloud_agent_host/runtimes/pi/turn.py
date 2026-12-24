"""When one pi turn is over, by what pi reports about itself."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from cloud_agent_host.drivers import JsonResidentTurn
from cloud_agent_host.harness_event import HarnessEvent
from cloud_agent_host.runtimes import ERROR, LIFECYCLE, PiRuntime, cut_by_runner, one_of
from cloud_agent_host.runtimes.events import RAW, raw_payload
from cloud_agent_host.runtimes.unreadable import OPTIONAL_FLAG, OPTIONAL_TEXT, require

if TYPE_CHECKING:
    from cloud_agent_host.container.sandbox import SandboxProcess
    from cloud_agent_host.runtimes.pi.session import PiRpcSession

#: How long pi may take to end a turn it was told to stop. A run, a tool or a retry's wait
#: ends at once; 0.73.1 finishes a compaction first, and both versions a plugin's command.
PI_STOP_S = 10.0
#: How long pi may take to say whether it is idle, which it does within milliseconds.
PI_ANSWER_S = 30.0
#: A provider that has failed for this long without one answer fails the turn.
PI_FAILING_S = 5 * 60.0
#: And so does one whose next try is further away than this.
PI_RETRY_WAIT_S = 2 * 60.0


class PiTurn(JsonResidentTurn[PiRuntime]):
    """One prompt, through every run and compaction pi makes of it.

    ``agent_end`` ends one run. What follows it is announced after it (0.73.1), or partly on
    it (``willRetry``, from 0.75.4): pi runs a failed request again, or compacts, and may then
    go on. Only an idle pi has ended the turn, and pi says so in answer to ``get_state``. It
    writes an announcement before it reads the next command, so an answer read with nothing
    announced ahead of it is the end. ``agent_settled`` (1.x) only prompts the question.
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
        #: The last run's failure, which counts once pi does not run it again.
        self._failure: str | None = None
        self._ran = False
        #: Whether pi's last news was a compaction, after which 0.73.1 runs what is queued.
        self._compacted = False
        #: Whether pi has said that the turn is over.
        self.over = False
        self._asked_at: float | None = None
        #: When the provider's present run of failures began.
        self._failing_since: float | None = None
        #: Why the host ended the retries, and when a stopped turn has to be over.
        self._gave_up: str | None = None
        self._over_by: float | None = None

    # -- what the turn waits for ---------------------------------------------

    @property
    def state_request(self) -> str:
        """The id of this turn's ``get_state`` commands; an earlier turn's answers differ."""
        return f"idle-{self.protocol_turn_id}"

    def deadline(self) -> float | None:
        """When the host ends the turn itself, on the monotonic clock, if nothing else does."""
        if self._cancelled or self._gave_up is not None:
            if self._over_by is None:
                self._over_by = time.monotonic() + PI_STOP_S
            return self._over_by
        if self._asked_at is None or not self._could_be_over():
            return None
        return self._asked_at + PI_ANSWER_S

    def _could_be_over(self) -> bool:
        return self._accepted and not self._running and not self._continues

    def _ask(self) -> None:
        self._asked_at = time.monotonic()
        self._pi.ask_state(self)

    # -- pi's lines ----------------------------------------------------------

    def observe(self, value: dict[str, Any]) -> bool:
        """Follow one line of pi's; whether it says that the turn is over."""
        kind = value.get("type")
        if kind == "response":
            return self._read_response(value)
        if one_of(kind, {"agent_start", "message_end", "agent_end"}):
            self._read_run(value)
        else:
            self._read_between_runs(value)
        return False

    def _read_run(self, value: dict[str, Any]) -> None:
        """Follow a run: its start, the messages pi saves, and its end."""
        kind = value["type"]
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
            self._continues = True
            self._limit_retries(value)
        elif kind == "auto_retry_end" and value.get("success") is True:
            self._failing_since = None
        elif kind == "auto_retry_end":
            self._goes_on(False)
        elif kind == "compaction_start":
            self._continues = True
        elif kind == "compaction_end":
            self._compacted = True
            self._goes_on(value.get("willRetry") is True)
        elif kind == "agent_settled":
            self._running = False
            self._goes_on(False)

    def _goes_on(self, continues: bool) -> None:
        self._continues = continues
        if not continues:
            self._ask()

    def _read_response(self, value: dict[str, Any]) -> bool:
        require(value, "success", *OPTIONAL_FLAG)
        if value.get("success") is not None:
            require(value, "id", *OPTIONAL_TEXT)  # Null as for ACP: it names none.
        data = value.get("data")
        if value.get("id") == self.protocol_turn_id and value.get("success") is True:
            self._accepted = True
            # 1.x says what became of the prompt. 0.73.1 only says that it is in hand, for a
            # command that a plugin has handled too.
            if isinstance(data, dict) and data.get("disposition") == "started":
                self._running = True
            else:
                self._ask()
            return False
        if value.get("id") != self.state_request or value.get("success") is not True:
            return False
        require(value, "data", dict)
        state = value["data"]
        require(state, "isStreaming", bool)
        require(state, "isCompacting", bool)
        idle = not state["isStreaming"] and not state["isCompacting"]
        if idle and self._compacted and state.get("pendingMessageCount"):
            return False  # A run begins a moment after this, unannounced.
        self._asked_at = None
        if state["isStreaming"] and not self._ran:
            self._running = True
        self.over = idle and self._could_be_over()
        return self.over

    def _limit_retries(self, value: dict[str, Any]) -> None:
        """End the retries of a provider that has failed too long, or asks for too long a wait."""
        now = time.monotonic()
        self._failing_since = self._failing_since or now
        delay_ms = value.get("delayMs")
        too_far = isinstance(delay_ms, int | float) and delay_ms > PI_RETRY_WAIT_S * 1000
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
            if self._cancelled or self._gave_up is not None
            else f"did not answer within {PI_ANSWER_S:.0f} seconds of its last run"
        )
        then = (
            "the next message continues the session pi saved"
            if self._pi.saved
            else "it had saved no session that a next message could continue"
        )
        text = f"pi {what}. Its process ends; {then}."
        return HarnessEvent(RAW, raw_payload(text, reason="retired"))
