"""The OpenCode/Kilo live session, read through the private loopback bridge."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any

from cloud_agent_host.bounded_output import HeldOutput
from cloud_agent_host.cli_events.harness_event import LINE, HarnessEvent
from cloud_agent_host.cli_events.normalized_event import (
    ERROR,
    LIFECYCLE,
    MESSAGE,
    RAW,
    SERVER_FAILED_PREFIX,
    THINKING,
    TOOL_RESULT,
    USAGE,
    cut_by_runner,
    one_of,
    raw_payload,
    reported_compaction,
)
from cloud_agent_host.cli_events.stream_deltas import StreamDelta
from cloud_agent_host.cli_events.unreadable_fields import OPTIONAL_FLAG, require, unreadable
from cloud_agent_host.driver_errors import ForkPointUnknown, session_gone
from cloud_agent_host.drivers import (
    DriverError,
    JsonResidentSession,
    JsonResidentTurn,
    ResidentLiveRuntime,
    TurnInput,
    question_choices,
)
from cloud_agent_host.runtimes.context_snapshot import bridge_report
from cloud_agent_host.runtimes.http_bridge.parts import (
    ContextRecords,
    RunningOutput,
    TextPart,
    answer_preview,
    compaction_event,
    cut_off,
    retry_event,
    tool_call_event,
)
from cloud_agent_shared.step_usage import step_usage

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.container.sandbox import SandboxProcess
    from cloud_agent_shared.interrupted_runs import NumberedTurns

logger = logging.getLogger(__name__)


def _http_agent_error_text(error: Any) -> str:
    """A session error's message, or its name: ``{name, data: {message, ...}}``."""
    if isinstance(error, dict):
        data = error.get("data")
        message = data.get("message") if isinstance(data, dict) else None
        return str(message or error.get("name") or "session failed")
    return str(error or "session failed")


#: The role kept for an assistant message that holds a compaction's summary.
_SUMMARY = "summary"


def _message_role(info: dict[str, Any]) -> str:
    """Whose words a message holds; the CLI's notes to itself are not the agent's."""
    role = str(info.get("role") or "")
    return _SUMMARY if role == "assistant" and info.get("summary") is True else role


def _command_end(part: dict[str, Any], state: dict[str, Any]) -> tuple[bool, dict[str, int]]:
    """Whether a shell command failed, and its exit status, which both servers call completed.

    A null status is a command that the server ended at its time limit, as its output says.
    """
    metadata = state.get("metadata")
    if part.get("tool") != "bash" or not isinstance(metadata, dict) or "exit" not in metadata:
        return False, {}
    code = metadata["exit"]
    if isinstance(code, int) and not isinstance(code, bool):
        return code != 0, {"exit_code": code}
    return code is None, {}


def _raw_row(line: str) -> HarnessEvent:
    """A bridge record stored as its bounded line."""
    return HarnessEvent(RAW, raw_payload(line), raw_line=line)


class HttpAgentLiveTurn(JsonResidentTurn[ResidentLiveRuntime]):
    """One OpenCode/Kilo activation, deduplicating mutable part updates."""

    def __init__(self, session: HttpAgentLiveSession, process: SandboxProcess) -> None:
        super().__init__(session, process)
        self.text_parts: dict[str, TextPart] = {}
        self.message_roles: dict[str, str] = {}
        #: Each part's kind, from its first update: a ``message.part.delta`` does not
        #: say whether it extends answer text or reasoning.
        self.part_types: dict[str, str] = {}
        #: What the three above keep: every part's text, whole, until the turn settles.
        self._held = HeldOutput("answer")
        #: The first part that had each call id; some providers count ids anew per answer.
        self.call_parts: dict[str, str] = {}
        #: The call of a tool part that ended without running, reported just ahead of
        #: the result the same update carries.
        self.unopened_call: HarnessEvent | None = None
        self.context = ContextRecords(self.ids_held)
        #: The commands this turn sent, whose refusals are its own.
        self.sent_commands: set[str] = set()
        #: Why the bridge is failing this turn, which it then settles as failed.
        self.bridge_failure: str | None = None
        #: Why the newest finished answer was cut off, if it was. The CLI goes on by itself
        #: after a cut tool call, so only the turn's last answer counts.
        self.cut_off: str | None = None
        #: What the next compaction to finish was started for.
        self.compaction_trigger: str | None = None
        self.running_output = RunningOutput()
        #: The ``task`` call that started each subagent's session.
        self.subagents: dict[str, str] = {}

    def set_text(self, part_id: str, message_id: str, text: str) -> None:
        """Keep a text part's whole text so far, and the message it belongs to."""
        known = self.text_parts.get(part_id) or TextPart("", "")
        self._held.hold_new(part_id, self.text_parts)
        self._held.change(added=message_id, dropped=known.message_id)
        self._held.change(added=text, dropped=known.text)
        self.text_parts[part_id] = TextPart(message_id, text)

    def extend_text(self, part_id: str, delta: str) -> None:
        """Extend a text part already kept."""
        self._held.change(added=delta)
        self.text_parts[part_id].extend(delta)

    def forget_message(self, message_id: str) -> None:
        """Drop the text parts of a message."""
        parts = self.text_parts.items()
        for part_id in [key for key, part in parts if part.message_id == message_id]:
            text = self.text_parts.pop(part_id).text
            self._held.change(added="", dropped=message_id + text)
            self._held.release(part_id)

    def take_summary(self) -> str:
        """The finished compaction's summary, which is then no longer kept."""
        parts = [
            part
            for part in self.text_parts.values()
            if self.message_roles.get(part.message_id) == _SUMMARY
        ]
        written = [part.text for part in parts]
        for owner in {part.message_id for part in parts}:
            self.forget_message(owner)
        return "\n\n".join(text for text in written if text.strip())

    def note(self, known: dict[str, str], native_id: str, value: str) -> None:
        """Remember a message's role or a part's kind."""
        self._held.hold_new(native_id, known)
        self._held.change(added=value, dropped=known.get(native_id, ""))
        known[native_id] = value

    def call_id_of(self, part: dict[str, Any], part_id: str) -> str:
        """The id of a tool part's call: its own, or the part's if another part had it."""
        call_id = str(part.get("callID") or part_id)
        if call_id not in self.call_parts:
            self.ids_held.hold(call_id)
            self.ids_held.change(added=part_id)
            self.call_parts[call_id] = part_id
        return call_id if self.call_parts[call_id] == part_id or not part_id else part_id

    def note_subagent(self, part: dict[str, Any], state: dict[str, Any], call_id: str) -> None:
        """Remember whose session a ``task`` call opened, or took up again."""
        metadata = state.get("metadata")
        session = metadata.get("sessionId") if isinstance(metadata, dict) else None
        if part.get("tool") == "task" and isinstance(session, str) and session:
            self.ids_held.hold_new(session, self.subagents)
            self.subagents[session] = call_id

    def sent(self, command_id: Any) -> bool:
        """Whether a refused command may be this turn's; an earlier turn's can arrive late."""
        return (
            not command_id
            or command_id == self.protocol_turn_id
            or command_id in self.sent_commands
        )

    def _held_back_events(self) -> list[HarnessEvent]:
        output = [HarnessEvent(RAW, row) for row in self.running_output.overdue()]
        return [*super()._held_back_events(), *output]

    @property
    def stopped(self) -> bool:
        """Whether a Stop has interrupted this turn."""
        return self._cancelled


def _ends_turn(value: dict[str, Any], turn: JsonResidentTurn[ResidentLiveRuntime]) -> bool:
    """Whether a ``fatal`` or ``command_error`` ends ``turn``; a question's reply may fail alone."""
    command_id = value.get("id")
    return value.get("bridge") == "fatal" or command_id == "" or command_id == turn.protocol_turn_id


def _bridge_failure_event(detail: str, line: str, turn: HttpAgentLiveTurn) -> HarnessEvent:
    """Why the bridge ended the turn, except during a Stop.

    A stopped turn's failure is the Stop's (an abort that timed out), whose cost the
    run's outcome already tells.
    """
    if turn.stopped:
        return _raw_row(line)
    return HarnessEvent(ERROR, cut_by_runner({"text": detail}, text=2000), raw_line=line)


#: The server's events the answer is put together from.
_TEXT_EVENTS = frozenset({"message.updated", "message.part.updated", "message.part.delta"})


def _unreadable_text_event(event: dict[str, Any], turn: HttpAgentLiveTurn) -> str | None:
    """What keeps one of :data:`_TEXT_EVENTS` from being read."""
    kind = event.get("type")
    if not one_of(kind, _TEXT_EVENTS):
        return None
    properties = event.get("properties")
    if not isinstance(properties, dict):
        return unreadable(event, "properties", dict)
    if kind == "message.part.delta":
        return _unreadable_delta(properties, turn)
    field = "info" if kind == "message.updated" else "part"
    held = properties.get(field)
    if not isinstance(held, dict):
        return unreadable(properties, field, dict)
    if kind == "message.updated":
        return unreadable(held, "id", str) or unreadable(held, "role", str)
    problem = unreadable(held, "type", str)
    if problem is not None or held.get("type") != "text":
        return problem
    problem = unreadable(held, "id", str) or unreadable(held, "messageID", str)
    if problem is not None or turn.message_roles.get(held.get("messageID") or "") == "user":
        return problem  # The prompt, or what the server put beside it.
    return unreadable(held, "text", str) or unreadable(held, "synthetic", *OPTIONAL_FLAG)


def _unreadable_delta(properties: dict[str, Any], turn: HttpAgentLiveTurn) -> str | None:
    """What keeps a delta from being read, unless its part is known not to be text."""
    problem = unreadable(properties, "partID", str)
    if problem is not None:
        return problem
    if turn.part_types.get(properties.get("partID") or "", "text") != "text":
        return None
    return unreadable(properties, "field", str) or unreadable(properties, "delta", str)


def _text_part(
    part: dict[str, Any], part_id: str, line: str, turn: HttpAgentLiveTurn
) -> HarnessEvent:
    """Keep a text part's whole text so far, and preview it if it is the answer's."""
    if not part_id:
        return HarnessEvent(LINE, raw_line=line)
    if part.get("ignored") is True:
        # Kilo's notice that the answer reached the output limit, which the turn's end tells.
        return _raw_row(line)
    # User prompts also emit text parts, perhaps before their message metadata:
    # settlement resolves whose each one is.
    turn.set_text(part_id, str(part.get("messageID") or ""), str(part.get("text") or ""))
    if (injected := turn.context.text_part(part, part_id, turn)) is not None:
        return injected
    timing = part.get("time")
    ended = isinstance(timing, dict) and bool(timing.get("end"))
    return answer_preview(turn, part_id, ended=ended, line=line)


def _text_delta(properties: dict[str, Any], line: str, turn: HttpAgentLiveTurn) -> HarnessEvent:
    """Extend a text part by one token and preview it."""
    part_id = str(properties["partID"])
    if part_id not in turn.text_parts:
        turn.set_text(part_id, str(properties.get("messageID") or ""), "")
    delta = str(properties.get("delta") or "")
    turn.extend_text(part_id, delta)
    return answer_preview(turn, part_id, ended=False, line=line, delta=delta)


def _reasoning_part(part: dict[str, Any], line: str) -> HarnessEvent:
    """A reasoning part's thinking, once it is complete."""
    timing = part.get("time")
    if isinstance(timing, dict) and timing.get("end"):
        text = str(part.get("text") or "")
        return HarnessEvent(THINKING, cut_by_runner({"text": text}, text=4000), raw_line=line)
    return _raw_row(line)


class HttpAgentLiveSession(JsonResidentSession[ResidentLiveRuntime]):
    """OpenCode/Kilo serve hidden behind the private loopback bridge."""

    #: Whether the server has begun an answer in the session. The prompt's message is stored and
    #: reported before its text, so that report does not say that the text is there.
    _holds_the_prompt = False

    @property
    def saved_session_id(self) -> str | None:
        """Named once the prompt is stored: without it the server opens the session as an empty one."""
        return self.runtime.session_id if self._holds_the_prompt else None

    def _initialize_protocol(self) -> None:
        ready = self._read_until(lambda value: one_of(value.get("bridge"), {"ready", "fatal"}))
        if self._resume_session_id and ready.get("bridge") != "ready":
            missing = f"GET /session/{self._resume_session_id} returned 404"
            if missing in str(ready.get("detail")):
                raise session_gone(self.runtime.name)
        if ready.get("bridge") != "ready":
            raise DriverError(f"{self.runtime.name} live bridge failed: {ready.get('detail')}")
        session_id = str(ready.get("session_id") or "")
        if not session_id:
            raise DriverError(f"{self.runtime.name} bridge returned no session id")
        if self._resume_session_id and session_id != self._resume_session_id:
            raise session_gone(self.runtime.name)
        self.runtime.session_id = session_id

    def _new_turn(self) -> HttpAgentLiveTurn:
        assert self._process is not None
        return HttpAgentLiveTurn(self, self._process)

    def _start_protocol_turn(
        self, turn_input: TurnInput, turn: JsonResidentTurn[ResidentLiveRuntime]
    ) -> None:
        request_id = self._request_id("turn")
        turn.protocol_turn_id = request_id
        self._write_json(
            {
                "id": request_id,
                "type": "turn",
                "prompt": turn_input.prompt,
                "prompt_lead": list(turn_input.prompt_lead),
            },
            activation=turn,
            activate=True,
        )

    def line_settles_turn(
        self, line: str, turn: JsonResidentTurn[ResidentLiveRuntime]
    ) -> tuple[bool, bool, bool]:
        """Recognize the bridge settlement or command failure for this turn."""
        assert isinstance(turn, HttpAgentLiveTurn)
        value = self.read_line(line)
        if value is None:
            return False, False, False
        require(value, "bridge", str)
        bridge = value.get("bridge")
        if bridge == "settled":
            require(value, "turn_id", str)
        elif bridge == "command_error":
            require(value, "id", str)
        elif bridge == "event":
            self._require_readable_kind(value)
        if bridge == "settled" and value.get("turn_id") == turn.protocol_turn_id:
            if value.get("retire") is True:
                # The server would not run the next turn. A new one goes on with the chat.
                self.retire_after_turn = True
            turn.prompt_lost = value.get("prompt_lost") is True
            return True, value.get("status") != "completed" or turn.cut_off is not None, True
        if one_of(bridge, {"fatal", "command_error"}) and _ends_turn(value, turn):
            return True, True, False
        return False, False, False

    @staticmethod
    def _require_readable_kind(value: dict[str, Any]) -> None:
        """Fail on an event that may be a question, which the server waits on."""
        require(value, "event", dict)
        event = value.get("event")
        if not isinstance(event, dict):
            return
        require(event, "type", str)
        if event.get("type") != "question.asked":
            return
        require(value, "turn_id", str)
        require(event, "properties", dict)
        properties = event.get("properties")
        if isinstance(properties, dict):
            require(properties, "id", str)
            require(properties, "sessionID", str)

    def unreadable_answer(
        self, value: dict[str, Any], turn: JsonResidentTurn[ResidentLiveRuntime]
    ) -> str | None:
        """An event that may hold the answer's text, or say whose text is whose."""
        assert isinstance(turn, HttpAgentLiveTurn)
        event = value.get("event")
        if value.get("bridge") != "event" or not isinstance(event, dict):
            return None
        problem = _unreadable_text_event(event, turn)
        if problem is None and one_of(event.get("type"), _TEXT_EVENTS):
            problem = None if self.line_only_reports(value) else unreadable(value, "turn_id", str)
        return problem

    def stream_delta(
        self, line: str, turn: JsonResidentTurn[ResidentLiveRuntime]
    ) -> StreamDelta | None:
        """This turn's per-token delta of a part other than answer text, which is only previewed."""
        assert isinstance(turn, HttpAgentLiveTurn)
        if "message.part.delta" not in line:
            return None
        value = self.read_line(line)
        if (
            value is None
            or value.get("bridge") != "event"
            or value.get("turn_id") != turn.protocol_turn_id
        ):
            return None
        event = value.get("event")
        properties = event.get("properties") if isinstance(event, dict) else None
        if (
            not isinstance(event, dict)
            or event.get("type") != "message.part.delta"
            or not isinstance(properties, dict)
            or not isinstance(properties.get("delta"), str)
        ):
            return None
        if (
            properties.get("field") == "text"
            and turn.part_types.get(str(properties.get("partID") or "")) == "text"
        ):
            return None
        # Both servers give every event an id of its own, which would keep a part's deltas from
        # being merged and count each of them as another stream.
        event = {name: field for name, field in event.items() if name != "id"}
        return StreamDelta(
            {**value, "event": event},
            ("event", "properties", "delta"),
            properties["delta"],
            line,
            lambda _merged, merged_line: _raw_row(merged_line),
            item=str(properties.get("partID") or ""),
            channel=str(properties.get("field") or ""),
        )

    def ended_item(self, value: dict[str, Any]) -> str | None:
        """The part an update says is over: a timed part's end, or a tool call's result."""
        event = value.get("event")
        properties = event.get("properties") if isinstance(event, dict) else None
        part = properties.get("part") if isinstance(properties, dict) else None
        if not isinstance(part, dict):
            return None
        timing, state = part.get("time"), part.get("state")
        ended = (isinstance(timing, dict) and bool(timing.get("end"))) or (
            isinstance(state, dict) and one_of(state.get("status"), {"completed", "error"})
        )
        return str(part.get("id") or "") if ended else None

    def line_only_reports(self, value: dict[str, Any]) -> bool:
        """A context report, a status, a compaction, or an update of a tool or reasoning part."""
        if value.get("bridge") == "context":
            return True
        event = value.get("event")
        if value.get("bridge") != "event" or not isinstance(event, dict):
            return False
        if one_of(event.get("type"), {"session.status", "session.compacted"}):
            return True
        properties = event.get("properties")
        part = properties.get("part") if isinstance(properties, dict) else None
        return (
            event.get("type") == "message.part.updated"
            and isinstance(part, dict)
            and one_of(part.get("type"), {"tool", "reasoning"})
        )

    def event_for_protocol_line(
        self, line: str, turn: JsonResidentTurn[ResidentLiveRuntime]
    ) -> HarnessEvent:
        """Normalize one OpenCode/Kilo bridge event for the active turn."""
        assert isinstance(turn, HttpAgentLiveTurn)
        value = self.read_line(line)
        if value is None:
            return HarnessEvent(LINE, raw_line=line)
        bridge = value.get("bridge")
        turn.settle_question_reply(value)
        if (
            one_of(bridge, {"event", "settled", "context"})
            and value.get("turn_id") != turn.protocol_turn_id
        ):
            return _raw_row(line)
        if bridge == "event":
            return self._native_event(value.get("event"), line, turn)
        if bridge == "settled":
            # events_for_protocol_line reports the answer, one message per part.
            return HarnessEvent(LIFECYCLE, {"phase": "result"}, raw_line=line)
        if bridge == "summarizing" and value.get("turn_id") == turn.protocol_turn_id:
            report = reported_compaction(trigger="overflow")
            return HarnessEvent(LIFECYCLE, {"phase": "compaction_start", "compaction": report})
        if bridge == "context":
            return HarnessEvent(LIFECYCLE, bridge_report(value, runtime=self.runtime.name))
        if bridge == "command_error" and not turn.sent(value.get("id")):
            return _raw_row(line)
        if one_of(bridge, {"fatal", "command_error"}):
            prefix = SERVER_FAILED_PREFIX if _ends_turn(value, turn) else ""
            return _bridge_failure_event(f"{prefix}{value.get('detail') or ''}", line, turn)
        if bridge == "diagnostic" and value.get("turn_id") == turn.protocol_turn_id:
            # What the bridge says of the model is not a failure of the agent's server.
            prefix = "" if value.get("cause") == "model" else SERVER_FAILED_PREFIX
            turn.bridge_failure = f"{prefix}{value.get('detail') or ''}"
        return _raw_row(line)

    def _native_event(self, event: Any, line: str, turn: HttpAgentLiveTurn) -> HarnessEvent:
        """Hand one event of the CLI's own server to the handler for its type."""
        event = event if isinstance(event, dict) else {}
        event_type = event.get("type")
        properties = event.get("properties")
        properties = properties if isinstance(properties, dict) else {}
        if event_type == "question.asked":
            self._question_asked(properties, turn)
        elif one_of(event_type, {"question.replied", "question.rejected"}):
            native_id = properties.get("requestID")
            if isinstance(native_id, str):
                turn.forget_question(native_id)
        elif event_type == "message.updated":
            self._message_updated(properties, turn)
        elif event_type == "message.removed":
            # Kilo summarizes a long chat in pieces, each in a message it then removes.
            turn.forget_message(str(properties.get("messageID") or ""))
        elif event_type == "session.compacted":
            trigger, turn.compaction_trigger = turn.compaction_trigger, None
            return compaction_event(turn.take_summary(), trigger, line)
        elif event_type == "message.part.updated":
            return self._part_updated(properties.get("part"), line, turn)
        elif (
            event_type == "message.part.delta"
            and properties.get("field") == "text"
            and turn.part_types.get(str(properties.get("partID") or "")) == "text"
        ):
            return _text_delta(properties, line, turn)
        elif event_type == "session.status":
            retry = retry_event(properties.get("status"), line)
            if retry is not None:
                return retry
        elif event_type == "session.error":
            return HarnessEvent(
                ERROR,
                cut_by_runner({"text": _http_agent_error_text(properties.get("error"))}, text=2000),
                raw_line=line,
            )
        return _raw_row(line)

    def _message_updated(self, properties: dict[str, Any], turn: HttpAgentLiveTurn) -> None:
        """Note whose a message is, and that an answer in the session follows the stored prompt."""
        info = properties.get("info")
        if not isinstance(info, dict) or not info.get("id"):
            return
        turn.note(turn.message_roles, str(info["id"]), _message_role(info))
        session_id = info.get("sessionID") or properties.get("sessionID")
        if info.get("role") == "assistant" and session_id == self.runtime.session_id:
            self._holds_the_prompt = True

    def _question_asked(self, properties: dict[str, Any], turn: HttpAgentLiveTurn) -> None:
        """Keep a native question for the UI to answer, or reject a malformed one."""
        native_id = properties.get("id")
        if (
            not isinstance(native_id, str)
            or not native_id
            or properties.get("sessionID") != self.runtime.session_id
        ):
            return
        questions = question_choices(properties.get("questions"), dialect="http")

        def reply(
            command_id: str,
            answers: list[list[str]] | None,
            admission: Callable[[], bool] | None = None,
        ) -> None:
            turn.sent_commands.add(command_id)
            self._write_json(
                {
                    "id": command_id,
                    "type": "question",
                    "turn_id": turn.protocol_turn_id,
                    "request_id": native_id,
                    "reject": answers is None,
                    "answers": answers or [],
                },
                activation=turn,
                admission=admission,
            )

        if not questions:
            # Otherwise a tool stays blocked behind a question the UI cannot present.
            command_id = self._request_id("question")
            turn.ids_held.hold(command_id)
            reply(command_id, None)
            return

        def respond(
            answers: dict[str, list[str]],
            reject: bool,
            admission: Callable[[], bool],
        ) -> None:
            command_id = self._request_id("question")
            turn.track_question_reply(command_id, native_id)
            chosen = None if reject else [answers[question["id"]] for question in questions]
            reply(command_id, chosen, admission)

        turn.remember_question(native_id, questions, respond)

    def _part_updated(self, part: Any, line: str, turn: HttpAgentLiveTurn) -> HarnessEvent:
        """Record a message part's kind and hand the part to that kind's handler."""
        part = part if isinstance(part, dict) else {}
        part_type = part.get("type")
        part_id = str(part.get("id") or "")
        if part_type == "step-finish":
            return self._step_finished(part, line, turn)
        if part_id and part_type:
            turn.note(turn.part_types, part_id, str(part_type))
        if part_type == "text":
            return _text_part(part, part_id, line, turn)
        if part_type == "reasoning":
            if turn.message_roles.get(str(part.get("messageID") or "")) == _SUMMARY:
                return _raw_row(line)
            return _reasoning_part(part, line)
        if part_type == "compaction":
            automatic = "auto" if part.get("auto") is True else "manual"
            turn.compaction_trigger = "overflow" if part.get("overflow") is True else automatic
        if part_type == "tool":
            return self._tool_part(part, part_id, line, turn)
        return _raw_row(line)

    def _step_finished(
        self, part: dict[str, Any], line: str, turn: HttpAgentLiveTurn
    ) -> HarnessEvent:
        """Count one finished model request: the agent's, a compaction's, or a subagent's.

        The bridge forwards nothing else of a subagent's session.
        """
        usage = step_usage(part)
        session = part.get("sessionID")
        if isinstance(session, str) and session != self.runtime.session_id:
            if usage is None:
                return HarnessEvent(LINE, raw_line=line)
            call = turn.subagents.get(session)
            owner = {"parent_tool_use_id": call} if call else {"agent_thread_id": session}
            return HarnessEvent(USAGE, {**usage, **owner}, raw_line=line)
        if turn.message_roles.get(str(part.get("messageID") or "")) != _SUMMARY:
            turn.cut_off = cut_off(part, self.runtime.name)
        return _raw_row(line) if usage is None else HarnessEvent(USAGE, usage, raw_line=line)

    def _tool_part(
        self, part: dict[str, Any], part_id: str, line: str, turn: HttpAgentLiveTurn
    ) -> HarnessEvent:
        """A tool part's call when it starts running, its output meanwhile, and its result."""
        state = part.get("state")
        state = state if isinstance(state, dict) else {}
        call_id = turn.call_id_of(part, part_id)
        turn.note_subagent(part, state, call_id)
        status = state.get("status")
        pruned = turn.context.tool_part(self.runtime.name, part, call_id, line)
        if pruned is not None:
            return pruned
        # Both servers open a tool part as pending, with an empty input, while the model
        # is still writing the call's arguments; the running update first carries them.
        if status == "running" and call_id not in turn.reported_tools:
            turn.note_reported(call_id)
            return tool_call_event(part, state, call_id, line)
        if one_of(status, {"completed", "error"}):
            turn.running_output.ended(call_id)
            if call_id not in turn.reported_tools:
                # An interrupt ended the call before it ran.
                turn.note_reported(call_id)
                turn.unopened_call = tool_call_event(part, state, call_id, line)
            content = str(state.get("output") or state.get("error") or "")
            # A task's result is its subagent's whole answer, so only the marked event
            # bound applies to it.
            clipped = part.get("tool") != "task" and len(content) > 4000
            failed, exit_code = _command_end(part, state)
            return HarnessEvent(
                TOOL_RESULT,
                cut_by_runner(
                    {
                        "tool_use_id": call_id,
                        "is_error": status == "error" or failed,
                        "content": content,
                        **exit_code,
                        **({"truncated": True} if clipped else {}),
                    },
                    **({"content": 4000} if clipped else {}),
                ),
                raw_line=line,
            )
        if status == "running" and not turn.running_output.due(call_id, state, line):
            return HarnessEvent(LINE, raw_line=line)
        return _raw_row(line)

    def events_for_protocol_line(
        self, line: str, turn: JsonResidentTurn[ResidentLiveRuntime]
    ) -> list[HarnessEvent]:
        """At settlement, the assistant's answer: one message per text part.

        Each carries its part's ``preview_id``, so it takes its preview's place between
        the tool calls. The update ending a call that never ran also stands for its
        call, which comes first.
        """
        assert isinstance(turn, HttpAgentLiveTurn)
        value = self.read_line(line)
        if (
            value is None
            or value.get("bridge") != "settled"
            or value.get("turn_id") != turn.protocol_turn_id
        ):
            # A line that failed halfway leaves none of its call to this one.
            turn.unopened_call = None
            event = self.event_for_protocol_line(line, turn)
            opened, turn.unopened_call = turn.unopened_call, None
            return [event] if opened is None else [opened, event]
        turn.preview.clear()
        injected = turn.context.pending(turn)
        answer = [
            HarnessEvent(MESSAGE, {"text": text, "preview_id": part_id}, raw_line=line)
            for part_id, part in turn.text_parts.items()
            if turn.message_roles.get(part.message_id) == "assistant"
            and (text := part.text).strip()
            and not turn.context.is_synthetic(part_id)
        ]
        ended = answer or [self.event_for_protocol_line(line, turn)]
        failed = value.get("status") != "completed"
        if failed and turn.bridge_failure is not None and not turn.stopped:
            ended.append(_bridge_failure_event(turn.bridge_failure, line, turn))
        elif not failed and turn.cut_off is not None:
            ended.append(HarnessEvent(ERROR, {"text": turn.cut_off}, raw_line=line))
        return [*injected, *ended]

    def interrupt_turn(self, turn: JsonResidentTurn[ResidentLiveRuntime]) -> None:
        """Interrupt only the active bridge turn on the resident session."""
        self._write_json(
            {
                "id": self._request_id("interrupt"),
                "type": "interrupt",
                "turn_id": turn.protocol_turn_id,
            },
            activation=turn,
            end_activation=True,
            allow_ended_activation=True,
        )

    def fork_native(
        self,
        *,
        source_session_id: str,
        operation_id: str,
        source_native_turn_no: int,
        numbered: NumberedTurns | None = None,
    ) -> str:
        """Create an OpenCode/Kilo child at one settled native turn.

        Refused if the turn cannot be told from the count of the history's prompts.
        """
        if source_session_id != self.runtime.session_id:
            raise DriverError(f"{self.runtime.name} fork source no longer matches")
        request_id = self._request_id(f"fork-{operation_id}")
        self._write_json(
            {
                "id": request_id,
                "type": "fork",
                "source_native_turn_no": source_native_turn_no,
                "latest_native_turn_no": numbered.latest if numbered else None,
                "interrupted_to": numbered.interrupted_to if numbered else 0,
                "interrupted_after": numbered.interrupted_after if numbered else 0,
            }
        )
        response = self._read_until(
            lambda value: (
                one_of(value.get("bridge"), {"fork_result", "command_error", "fatal"})
                and (value.get("id") is None or one_of(value.get("id"), {"", request_id}))
            )
        )
        if response.get("fork_point_unknown") is True:
            logger.warning("%s fork refused: %s", self.runtime.name, response.get("detail"))
            raise ForkPointUnknown
        if response.get("bridge") != "fork_result":
            raise DriverError(f"{self.runtime.name} fork failed: {response.get('detail')}")
        child_id = str(response.get("session_id") or "")
        if not child_id or child_id == source_session_id:
            raise DriverError(f"{self.runtime.name} fork returned an invalid child id")
        return child_id

    def close(self) -> None:
        """Let the HTTP server flush SQLite before using the kill backstop."""
        self._closed = True
        process = self._process
        if process is None:
            return
        process.close_stdin()
        deadline = time.monotonic() + 6
        while process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        if process.poll() is None:
            process.kill()
        process.wait()
