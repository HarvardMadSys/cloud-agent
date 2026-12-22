"""pi's live session: its RPC mode over one resident process."""

from __future__ import annotations

from typing import Any

from cloud_agent_host.drivers import (
    DriverError,
    JsonResidentSession,
    JsonResidentTurn,
    TurnInput,
)
from cloud_agent_host.harness_event import LINE, HarnessEvent
from cloud_agent_host.runtimes import ERROR, LIFECYCLE, PiRuntime, cut_by_runner, one_of
from cloud_agent_host.runtimes.unreadable import OPTIONAL_FLAG, OPTIONAL_TEXT, require, unreadable


class PiRpcSession(JsonResidentSession[PiRuntime]):
    """pi RPC mode with an explicit native session locator (verified on 0.73.1 and 1.2.0)."""

    def _command(self, label: str, command: dict[str, Any]) -> tuple[dict[str, Any], Any]:
        """Send a command; return its response, and its ``data`` if it succeeded."""
        request_id = self._request_id(label)
        self._write_json({"id": request_id, **command})
        response = self._read_until(
            lambda value: value.get("type") == "response" and value.get("id") == request_id
        )
        data = response.get("data") if response.get("success") is True else None
        return response, data if isinstance(data, dict) else {}

    def _initialize_protocol(self) -> None:
        response, state = self._command("state", {"type": "get_state"})
        if response.get("success") is not True:
            raise DriverError(f"pi get_state failed: {response.get('error')}")
        session_id = state.get("sessionId")
        if not session_id:
            raise DriverError("pi get_state returned no session id")
        if self._resume_session_id and session_id != self._resume_session_id:
            raise DriverError("pi resumed a different native session")
        self.runtime.session_id = str(session_id)

    def _start_protocol_turn(
        self, turn_input: TurnInput, turn: JsonResidentTurn[PiRuntime]
    ) -> None:
        request_id = self._request_id("prompt")
        turn.protocol_turn_id = request_id
        self._write_json(
            {"id": request_id, "type": "prompt", "message": turn_input.prompt},
            activation=turn,
            activate=True,
        )

    def line_settles_turn(
        self, line: str, turn: JsonResidentTurn[PiRuntime]
    ) -> tuple[bool, bool, bool]:
        """Recognize Pi's response failure or terminal agent-end event."""
        value = self.read_line(line)
        if value is None:
            return False, False, False
        require(value, "type", str)
        if value.get("type") == "response":
            require(value, "success", *OPTIONAL_FLAG)
            if value.get("success") is False:
                require(value, "id", *OPTIONAL_TEXT)  # Null as for ACP: it names none.
        elif value.get("type") == "agent_end":
            require(value, "willRetry", *OPTIONAL_FLAG)
        if self._prompt_refused(value, turn):
            return True, True, False
        # From 0.75.4 a transient failure ends the run with ``willRetry`` and pi runs it
        # again; the turn ends with the run that is not retried.
        if value.get("type") == "agent_end" and value.get("willRetry") is not True:
            return True, self.runtime.agent_error(value) is not None, True
        return False, False, False

    @staticmethod
    def _prompt_refused(value: dict[str, Any], turn: JsonResidentTurn[PiRuntime]) -> bool:
        """Whether ``value`` says the prompt failed before it ran; later failures end the agent."""
        return (
            value.get("type") == "response"
            and value.get("id") == turn.protocol_turn_id
            and value.get("success") is False
        )

    @staticmethod
    def _prompt_accepted(value: dict[str, Any], turn: JsonResidentTurn[PiRuntime]) -> bool:
        """Whether ``value`` is pi's answer that it took this turn's prompt."""
        return (
            value.get("type") == "response"
            and value.get("id") == turn.protocol_turn_id
            and value.get("success") is True
        )

    def unreadable_answer(
        self, value: dict[str, Any], turn: JsonResidentTurn[PiRuntime]
    ) -> str | None:
        """A message's update that may be a finished block of the answer."""
        if value.get("type") != "message_update":
            return None
        update = value.get("assistantMessageEvent")
        if not isinstance(update, dict):
            return unreadable(value, "assistantMessageEvent", dict)
        if update.get("type") == "text_end":
            return unreadable(update, "content", str)
        return unreadable(update, "type", str)

    #: Events that only report on the turn, the blocks of a message that do (``text_end`` is
    #: the answer), and the messages that do (an assistant's end releases its blocks).
    _REPORTS = frozenset({"compaction_start", "compaction_end", "auto_retry_start"})
    _REPORTED_BLOCKS = frozenset(
        {"text_delta", "thinking_delta", "toolcall_delta", "thinking_end", "toolcall_end"}
    )
    _REPORTED_MESSAGES = frozenset({"toolResult", "custom"})

    def line_only_reports(self, value: dict[str, Any]) -> bool:
        """A compaction, a retry, a preview, or a finished thinking, tool call or tool result."""
        kind = value.get("type")
        update, message = value.get("assistantMessageEvent"), value.get("message")
        if kind == "message_update":
            return isinstance(update, dict) and one_of(update.get("type"), self._REPORTED_BLOCKS)
        if kind == "message_end":
            return isinstance(message, dict) and one_of(
                message.get("role"), self._REPORTED_MESSAGES
            )
        return one_of(kind, self._REPORTS)

    def events_for_protocol_line(
        self, line: str, turn: JsonResidentTurn[PiRuntime]
    ) -> list[HarnessEvent]:
        """Every event a line stands for: an assistant's ``message_end`` can stand for several."""
        value = self.read_line(line)
        if value is not None and self._prompt_refused(value, turn):
            text = str(value.get("error") or "pi did not accept the prompt")
            return [HarnessEvent(ERROR, cut_by_runner({"text": text}, text=2000), raw_line=line)]
        if value is not None and self._prompt_accepted(value, turn):
            # RPC mode has no ``session`` line, so the turn's own start is this answer. pi
            # reports no model, tools or system prompt here: the event carries no harness.
            started = {"phase": "init", "session_id": self.runtime.session_id}
            return [HarnessEvent(LIFECYCLE, started, raw_line=line)]
        return [
            HarnessEvent(event.event_type, event.payload, raw_line=line)
            for event in self.runtime.parse_events(line)
        ] or [HarnessEvent(LINE, raw_line=line)]

    def interrupt_turn(self, turn: JsonResidentTurn[PiRuntime]) -> None:
        """Abort the active Pi RPC turn without closing its session process."""
        self._write_json(
            {"id": self._request_id("abort"), "type": "abort"},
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
    ) -> str:
        """Fork Pi before the next prompt, or clone at the current leaf."""
        if source_session_id != self.runtime.session_id:
            raise DriverError("pi fork source no longer matches the live session")
        if source_native_turn_no < 1:
            raise DriverError("pi fork turn must be positive")

        listed, data = self._command(f"fork-list-{operation_id}", {"type": "get_fork_messages"})
        messages = data.get("messages")
        if not isinstance(messages, list) or source_native_turn_no > len(messages):
            detail = listed.get("error") if listed.get("success") is not True else None
            raise DriverError(
                str(detail)
                if detail
                else "pi native history does not contain the requested fork turn "
                f"({source_native_turn_no} of "
                f"{len(messages) if isinstance(messages, list) else 0})"
            )

        command = {"type": "clone"}
        if source_native_turn_no < len(messages):
            # `fork` branches immediately *before* the selected user entry: turn N+1's
            # includes the whole Nth exchange, not the prompt the user is about to edit.
            next_message = messages[source_native_turn_no]
            entry_id = next_message.get("entryId") if isinstance(next_message, dict) else None
            if not isinstance(entry_id, str) or not entry_id:
                raise DriverError("pi next fork message has no native entry id")
            command = {"type": "fork", "entryId": entry_id}
        forked, data = self._command(f"fork-{operation_id}", command)
        if forked.get("command") != command["type"] or data.get("cancelled") is not False:
            raise DriverError(f"pi native fork failed: {forked.get('error') or data}")

        _state, data = self._command(f"fork-state-{operation_id}", {"type": "get_state"})
        child_id = data.get("sessionId")
        if not isinstance(child_id, str) or not child_id or child_id == source_session_id:
            raise DriverError("pi native fork returned an invalid child session id")
        self.runtime.session_id = child_id
        return child_id
