"""pi's live session: its RPC mode over one resident process."""

from __future__ import annotations

import contextlib
import json
import queue
import time
from typing import TYPE_CHECKING, Any

from cloud_agent_host.cli_events.harness_event import LINE, HarnessEvent
from cloud_agent_host.cli_events.normalized_event import ERROR, LIFECYCLE, cut_by_runner, one_of
from cloud_agent_host.cli_events.unreadable_fields import require, unreadable
from cloud_agent_host.container.process_output import pump_process
from cloud_agent_host.driver_errors import place_in_history, session_gone
from cloud_agent_host.drivers import (
    DriverError,
    JsonResidentSession,
    JsonResidentTurn,
    TurnInput,
)
from cloud_agent_host.member_setup.other_plugins import PLUGIN_PATHS_ENV
from cloud_agent_host.runtimes import PiRuntime
from cloud_agent_host.runtimes.pi import adapter
from cloud_agent_host.runtimes.pi.fork_point import (
    TURNS_COMMAND,
    end_of_turn,
    has_numbers,
    highest_turn,
    read_entries,
)
from cloud_agent_host.runtimes.pi.turn import PiTurn

if TYPE_CHECKING:
    from collections.abc import Iterator

    from cloud_agent_host.bounded_output import OutputPump
    from cloud_agent_shared.interrupted_runs import NumberedTurns

#: The host's own line in a turn's stream: pi let the turn's deadline pass.
_OVERDUE = json.dumps({"type": "host_overdue"})
#: What the bridge is told of a turn that ran without its number, and of a first one.
_LOST, _LOST_NEW = "lost", "lost new"
#: That, by session, though pi may not have noted it.
_LOST_NUMBERS: dict[str | None, str] = {}
#: The sources of commands that send a message to the model.
_MESSAGES = ("skill", "prompt")
#: How often a turn that waits for a line looks whether it was stopped meanwhile.
_POLL_S = 0.5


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

    #: A thread reads stdout, so that a turn can stop waiting for a line.
    _stdout: OutputPump[str] | None = None
    _stdout_ended = False
    #: How many of the lines that pi wrote before a deadline are still to be read.
    _late: int | None = None
    #: Whether the session's file holds an answered message. Until the first answer 0.73.1
    #: writes no message to it, and 1.2.0 the prompt alone.
    saved = False
    #: Whether pi has gone on since: it reports a message just before it writes it.
    _wrote_answer = False
    #: Whether plugins are loaded, whose commands pi's session may hold no trace of; and
    #: whether pi can number the turns of such a chat.
    _plugins = False
    _numbers_turns = False
    #: Whether the next turn is the first of a new session.
    _first_turn = False
    #: The request for this turn's number, until pi has answered it.
    _number_request: str | None = None

    def _initialize_protocol(self) -> None:
        assert self._process is not None and self._lines is not None
        self._stdout = pump_process(
            self._process,
            self._lines,
            name="pi-resident-output",
            log_ids=self._context.log_ids,
        )
        self._lines = self._pumped_lines(self._stdout)
        try:
            response, state = self._command("state", {"type": "get_state"})
        except DriverError as exc:
            # pi says so on stderr, and exits (0.73.1).
            missing = f"No session found matching '{self._resume_session_id}'"
            if self._resume_session_id and missing in str(exc):
                raise session_gone(self.runtime.name) from exc
            raise
        if response.get("success") is not True:
            raise DriverError(f"pi get_state failed: {response.get('error')}")
        session_id = state.get("sessionId")
        if not session_id:
            raise DriverError("pi get_state returned no session id")
        if self._resume_session_id and session_id != self._resume_session_id:
            raise session_gone(self.runtime.name)
        if self._context.base_env.get(PLUGIN_PATHS_ENV):
            self._look_for_numbers()
        self.runtime.session_id = str(session_id)
        self.saved = self._resume_session_id is not None and state.get("messageCount") != 0

    @property
    def saved_session_id(self) -> str | None:
        """Named once an answer is written: pi opens a session without one as a new, empty one."""
        return self.runtime.session_id if self._wrote_answer else None

    def _look_for_numbers(self) -> None:
        """Note that plugins are loaded, and whether the bridge can number the turns."""
        self._plugins = True
        self._first_turn = self._resume_session_id is None
        self._numbers_turns = (TURNS_COMMAND, adapter.PI_MCP_BRIDGE) in (
            self._extension_commands("commands") or ()
        )

    def _extension_commands(self, label: str) -> list[tuple[object, object]] | None:
        """The name and file of each command that is an extension's code; ``None`` if unknown.

        A skill or a prompt template is a message to the model. Only code can end a turn
        without one.
        """
        _response, data = self._command(label, {"type": "get_commands"})
        return self._extension_commands_in(data)

    @staticmethod
    def _extension_commands_in(data: dict[str, Any]) -> list[tuple[object, object]] | None:
        commands = data.get("commands")
        if not isinstance(commands, list) or not all(isinstance(c, dict) for c in commands):
            return None
        files = [(c, c.get("sourceInfo")) for c in commands if c.get("source") not in _MESSAGES]
        return [
            (command.get("name"), info.get("path") if isinstance(info, dict) else None)
            for command, info in files
        ]

    def _pumped_lines(self, stdout: OutputPump[str]) -> Iterator[str]:
        while not self._stdout_ended:
            try:
                line = stdout.get(_POLL_S)
            except queue.Empty:
                if not self._closed:
                    continue
                line = None
            if line is None:
                self._stdout_ended = True
            else:
                yield line

    def _new_turn(self) -> PiTurn:
        assert self._process is not None
        return PiTurn(self, self._process)

    def turn_lines(self, turn: JsonResidentTurn[PiRuntime]) -> Iterator[str]:
        """The process's lines for ``turn``, then :data:`_OVERDUE` if it ends none in time."""
        assert isinstance(turn, PiTurn)
        while self._prefetched:
            line = self._prefetched.popleft()
            self._prefetched_held.release(line)
            yield line
        while (next_line := self._line_in_time(turn)) is not None:
            yield next_line
        turn.expire()
        yield _OVERDUE

    def _line_in_time(self, turn: PiTurn) -> str | None:
        """The next line, or ``None`` once the turn's deadline has passed without one."""
        while self._stdout is not None and not self._stdout_ended and not self._closed:
            # Looked at again and again: a Stop sets a deadline while this waits.
            turn.ask_after_silence()
            deadline = turn.deadline()
            left = _POLL_S if deadline is None else deadline - time.monotonic()
            if left > 0:
                self._late = None
            else:
                # What pi wrote in time counts, though the reader comes to it late. A pi that
                # goes on writing does not put the end off.
                self._late = self._stdout.queue.qsize() if self._late is None else self._late - 1
                if self._late <= 0:
                    return None
            with contextlib.suppress(queue.Empty):
                line = self._stdout.get(min(max(left, 0), _POLL_S))
                if line is not None:
                    return line
                self._stdout_ended = True
        return self._next_line()

    def ask_state(self, turn: PiTurn, request_id: str) -> None:
        """Ask pi whether it is idle; ``turn`` reads the answer."""
        self._write_from(turn, {"id": request_id, "type": "get_state"})

    def send_abort(self, turn: PiTurn) -> None:
        """Tell pi to abort what ``turn`` is doing now."""
        self._write_from(turn, {"id": self._request_id("abort"), "type": "abort"})

    def ask_commands(self, turn: PiTurn) -> str:
        """Ask pi for its commands; returns the request's id."""
        request_id = self._request_id("stopped-commands")
        self._write_from(turn, {"id": request_id, "type": "get_commands"})
        return request_id

    def has_bridge_command(self, answer: dict[str, Any]) -> bool:
        """Whether pi's ``answer`` to :meth:`ask_commands` lists the bridge's command.

        The bridge of an older container lacks it, and pi would send the text to the model.
        """
        data = answer.get("data")
        listed = self._extension_commands_in(data) if isinstance(data, dict) else None
        return (TURNS_COMMAND, adapter.PI_MCP_BRIDGE) in (listed or ())

    def note_stop(self, turn: PiTurn) -> str:
        """Have the bridge tell the model that ``turn`` was stopped; returns the request's id."""
        request_id = self._request_id("stopped")
        message = f"/{TURNS_COMMAND} stopped"
        self._write_from(turn, {"id": request_id, "type": "prompt", "message": message})
        return request_id

    def _write_from(self, turn: PiTurn, command: dict[str, Any]) -> None:
        # A process whose input is gone says so by the end of its output.
        with contextlib.suppress(DriverError):
            self._write_json(command, activation=turn, allow_ended_activation=True)

    def _start_protocol_turn(
        self, turn_input: TurnInput, turn: JsonResidentTurn[PiRuntime]
    ) -> None:
        prompt = turn_input.prompt
        if self._numbers_turns:
            # pi runs a command before it reads its next line, so the number comes before all
            # that the turn adds. A turn that gets this far settles, or the chat ends with it.
            # The prompt waits for no answer: a number that fails costs the chat its Forks.
            lost = _LOST_NUMBERS.get(self.runtime.session_id)
            action = "new" if self._first_turn else "next"
            request_id = self._ask_turns("number", lost or action)
            self._number_request = None if lost else request_id
        elif self._plugins:
            self._note_lost_number()
        if prompt.startswith(f"/{TURNS_COMMAND}"):
            prompt = f" {prompt}"  # Only the host runs it: for pi this is text.
        request_id = self._request_id("prompt")
        turn.protocol_turn_id = request_id
        self._write_json(
            {"id": request_id, "type": "prompt", "message": prompt},
            activation=turn,
            activate=True,
        )

    def line_settles_turn(
        self, line: str, turn: JsonResidentTurn[PiRuntime]
    ) -> tuple[bool, bool, bool]:
        """Recognize a refused prompt, or pi's word that it is idle; see :class:`PiTurn`."""
        assert isinstance(turn, PiTurn)
        if line is _OVERDUE:
            self._lose_number()
            # The session pi saved outlives the process, and holds every message it finished.
            self.retire_after_turn = self.saved
            return True, turn.problem is not None, self.saved
        self._wrote_answer = self.saved
        value = self.read_line(line)
        if value is None:
            return False, False, False
        require(value, "type", str)
        self._watch_number(value)
        over = turn.observe(value)
        if over:
            self._lose_number()
            self._first_turn = False
        if self._prompt_refused(value, turn):
            return True, True, False
        return over, over and turn.problem is not None, over

    def _watch_number(self, value: dict[str, Any]) -> None:
        """Follow the bridge's command, whose failure pi reports before it answers it."""
        if value.get("type") == "extension_error":
            if value.get("extensionPath") == f"command:{TURNS_COMMAND}":
                self._lose_number()
        elif value.get("id") == self._number_request and value.get("success") is True:
            self._number_request = None

    def _lose_number(self) -> None:
        """If pi has not written this turn's number, note that, here and in the session."""
        if self._number_request is not None:
            self._number_request = None
            lost = self._note_lost_number()
            with contextlib.suppress(DriverError):
                self._ask_turns("number", lost)

    def _note_lost_number(self) -> str:
        """Remember that the session lacks this turn's number; returns what the bridge is told."""
        lost = _LOST_NEW if self._first_turn else _LOST
        return _LOST_NUMBERS.setdefault(self.runtime.session_id, lost)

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
        assert isinstance(turn, PiTurn)
        if line is _OVERDUE:
            return [turn.overdue_event(), turn.ending_event(line)]
        value = self.read_line(line)
        if value is not None and self._prompt_refused(value, turn):
            text = str(value.get("error") or "pi did not accept the prompt")
            return [HarnessEvent(ERROR, cut_by_runner({"text": text}, text=2000), raw_line=line)]
        if value is not None and self._prompt_accepted(value, turn):
            # RPC mode has no ``session`` line, so the turn's own start is this answer. pi
            # reports no model, tools or system prompt here: the event carries no harness.
            started = {"phase": "init", "session_id": self.runtime.session_id}
            return [HarnessEvent(LIFECYCLE, started, raw_line=line)]
        if value is not None and turn.is_state(value):
            return [turn.ending_event(line) if turn.over else HarnessEvent(LINE, raw_line=line)]
        if value is not None and one_of(
            value.get("command"), {"abort", "get_state", "get_commands"}
        ):
            return [HarnessEvent(LINE, raw_line=line)]  # Maybe an earlier turn's.
        if value is not None and str(value.get("id")).startswith("number-"):
            return [HarnessEvent(LINE, raw_line=line)]  # The answer to the turn's number.
        events = [
            HarnessEvent(event.event_type, event.payload, raw_line=line)
            for event in self.runtime.parse_events(line)
        ]
        if value is not None and value.get("type") == "agent_end" and events:
            # How the run ended comes last. It counts once pi does not go on.
            events.pop()
        return events or [HarnessEvent(LINE, raw_line=line)]

    def interrupt_turn(self, turn: JsonResidentTurn[PiRuntime]) -> None:
        """Abort the active Pi RPC turn without closing its session process."""
        self._write_json(
            {"id": self._request_id("abort"), "type": "abort"},
            activation=turn,
            end_activation=True,
            allow_ended_activation=True,
        )
        assert isinstance(turn, PiTurn)
        # pi may have nothing to abort, and then says nothing more by itself.
        turn.ask()

    def close(self) -> None:
        """End pi, and the thread that reads what it wrote last."""
        super().close()
        if self._stdout is not None:
            self._stdout.close(drain=True)

    def fork_native(
        self,
        *,
        source_session_id: str,
        operation_id: str,
        source_native_turn_no: int,
        numbered: NumberedTurns | None = None,
    ) -> str:
        """Fork Pi before the next prompt, or clone at the current leaf.

        Refused if the turn cannot be told from the count of the session's prompts.
        """
        if source_session_id != self.runtime.session_id:
            raise DriverError("pi fork source no longer matches the live session")
        if source_native_turn_no < 1:
            raise DriverError("pi fork turn must be positive")

        if self._plugins:
            self._fork_at_number(operation_id, source_native_turn_no, numbered)
        else:
            self._fork_at_message(operation_id, source_native_turn_no, numbered)

        _state, data = self._command(f"fork-state-{operation_id}", {"type": "get_state"})
        child_id = data.get("sessionId")
        if not isinstance(child_id, str) or not child_id or child_id == source_session_id:
            raise DriverError("pi native fork returned an invalid child session id")
        self.runtime.session_id = child_id
        return child_id

    def _fork_at_message(
        self, operation_id: str, turn_no: int, numbered: NumberedTurns | None
    ) -> None:
        """Move pi to a copy up to turn ``turn_no``: without plugins, each has one user message."""
        listed, data = self._command(f"fork-list-{operation_id}", {"type": "get_fork_messages"})
        messages = data.get("messages")
        if numbered is not None and isinstance(messages, list):
            turn_no = place_in_history(turn_no, prompts=len(messages), numbered=numbered)
        if not isinstance(messages, list) or turn_no > len(messages):
            detail = listed.get("error") if listed.get("success") is not True else None
            raise DriverError(
                str(detail)
                if detail
                else "pi native history does not contain the requested fork turn "
                f"({turn_no} of "
                f"{len(messages) if isinstance(messages, list) else 0})"
            )

        command = {"type": "clone"}
        if turn_no < len(messages):
            # `fork` branches immediately *before* the selected user entry: turn N+1's
            # includes the whole Nth exchange, not the prompt the user is about to edit.
            next_message = messages[turn_no]
            entry_id = next_message.get("entryId") if isinstance(next_message, dict) else None
            if not isinstance(entry_id, str) or not entry_id:
                raise DriverError("pi next fork message has no native entry id")
            command = {"type": "fork", "entryId": entry_id}
        forked, data = self._command(f"fork-{operation_id}", command)
        if forked.get("command") != command["type"] or data.get("cancelled") is not False:
            raise DriverError(f"pi native fork failed: {forked.get('error') or data}")

    def _fork_at_number(
        self, operation_id: str, turn_no: int, numbered: NumberedTurns | None
    ) -> None:
        """Move pi to a copy that ends where turn ``turn_no`` did, by the turns' own numbers.

        A chat from before turns were numbered is forked by its messages if no plugin has a
        command. That count is wrong where an extension takes prompts in an ``input`` handler or
        sends messages of its own, which pi does not report.
        """
        entry_id = None
        session = self._entries(operation_id) if self._numbers_turns else None
        # A plugin can have moved pi to a session of its own.
        if session is not None and session.get("id") == self.runtime.session_id:
            lost = _LOST_NUMBERS.get(self.runtime.session_id)
            if has_numbers(session):
                if numbered is not None:
                    turn_no = place_in_history(
                        turn_no, prompts=highest_turn(session), numbered=numbered
                    )
                entry_id = None if lost else end_of_turn(session, turn_no)
            elif lost != _LOST_NEW and self._extension_commands(
                f"fork-commands-{operation_id}"
            ) == [(TURNS_COMMAND, adapter.PI_MCP_BRIDGE)]:
                self._fork_at_message(operation_id, turn_no, numbered)
                return
        if entry_id is None:
            raise DriverError(
                f"pi native history does not contain the requested fork turn ({turn_no})"
            )
        request_id = self._ask_turns(f"fork-{operation_id}", f"fork {entry_id}")
        self._read_until(lambda value: value.get("id") == request_id)

    def _entries(self, operation_id: str) -> dict[str, Any] | None:
        """The session's entries, as the bridge reports them; ``None`` if it does not."""
        request_id = self._ask_turns(f"fork-list-{operation_id}", "list")
        said = self._read_until(
            lambda value: value.get("id") == request_id or read_entries(value) is not None
        )
        session = read_entries(said)
        if session is not None:
            self._read_until(lambda value: value.get("id") == request_id)
        return session

    def _ask_turns(self, label: str, action: str) -> str:
        """Run the bridge's command; returns the id that pi's answer to it has."""
        request_id = self._request_id(label)
        message = f"/{TURNS_COMMAND} {action}"
        self._write_json({"id": request_id, "type": "prompt", "message": message})
        return request_id
