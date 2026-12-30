"""Claude Code's live session: stream-json turns on one resident process."""

from __future__ import annotations

import contextlib
import json
import math
import queue
import re
import sys
import threading
import time
import uuid
from collections import deque
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Literal

from cloud_agent_host.bounded_output import HeldOutput, OutputPump
from cloud_agent_host.cli_events.harness_event import LINE, HarnessEvent
from cloud_agent_host.cli_events.line_guard import events_or_raw_line
from cloud_agent_host.cli_events.normalized_event import ERROR, LIFECYCLE, one_of
from cloud_agent_host.cli_events.unreadable_fields import OPTIONAL_TEXT, unreadable, unreadable_text
from cloud_agent_host.container.sandbox import STATE_MOUNT_TARGET
from cloud_agent_host.driver_errors import UnreadableLine, session_gone
from cloud_agent_host.drivers import (
    CommandsLeft,
    DriverError,
    HarnessSession,
    HarnessTurn,
    InputOutcome,
    LaunchContext,
    LiveDriver,
    NativeProcessInput,
    PendingInput,
    StaleActivationWrite,
    TurnInput,
    TurnResult,
    question_choices,
    user_message_event,
)
from cloud_agent_host.observe.tool_windows import hook_settings
from cloud_agent_host.runtimes import ClaudeCodeRuntime
from cloud_agent_host.runtimes.claude.background import (
    BackgroundWork,
    SessionTasks,
    is_task_notification,
    is_task_record,
    json_object,
    require_readable,
)
from cloud_agent_host.runtimes.claude.late_messages import id_in_turn, id_sent_again
from cloud_agent_host.runtimes.claude.usage import SessionUsage
from cloud_agent_host.shortened_record import SHORTENED
from cloud_agent_host.subscription_sign_in import refused_sign_in
from cloud_agent_shared.log_context import bind
from cloud_agent_shared.shared_protocol import (
    INPUT_PROCESS_GONE,
    INPUT_TURN_ENDED,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from cloud_agent_host.container.sandbox import SandboxProcess


#: Claude answers a message it had not read by its result as a new turn of its own, at once.
#: How long to wait for that turn to start, and to end once interrupted.
CLAUDE_UNANSWERED_START_S = 5.0
CLAUDE_UNANSWERED_END_S = 60.0
#: How long the next prompt waits for a turn that Claude opened by itself between turns.
CLAUDE_HANDOVER_S = 5.0
#: How long a turn's end waits for Claude to stop the tasks that must end with it.
CLAUDE_STOP_TASKS_S = 5.0
#: How long a stopped turn waits for how its agents' tool calls ended. Claude writes that within
#: a tenth of a second.
CLAUDE_AGENT_CALLS_S = 1.0
#: How soon the reader of an idle process notices that the next turn is starting.
CLAUDE_IDLE_POLL_S = 0.1
#: How long a process on its owner's Claude sign-in waits for the list of its models.
CLAUDE_MODELS_S = 5.0
#: Claude Code's alias for whichever model it would choose, listed beside that model.
_DEFAULT_ALIAS = "default"


#: How many requests in a row the provider refuses with a 401 before the turn ends: about two
#: seconds of the CLI's retries.
KEY_REFUSALS = 3
#: What the owner reads then.
KEY_REFUSED_TEXT = (
    "The model provider refused the connection's API key (HTTP 401). Update the key in "
    "Settings → Models, then send your message again."
)


#: The lines that only report on the turn: neither the answer nor the end.
_REPORTS = frozenset({"stream_event", "user", "rate_limit_event"})


def _only_reports(record: dict[str, Any] | None) -> bool:
    """Whether a turn goes on the same without this line (``cli_events.line_guard``).

    The ``init`` line names the session.
    """
    if record is None:
        return False
    subtype = record.get("subtype")
    return one_of(record.get("type"), _REPORTS) or (
        record.get("type") == "system" and isinstance(subtype, str) and subtype != "init"
    )


def _unreadable_answer(record: dict[str, Any]) -> str | None:
    """What keeps an ``assistant`` line from being read, unless it is a subagent's."""
    owner = record.get("parent_tool_use_id")
    if record.get("type") != "assistant" or (isinstance(owner, str) and owner):
        return None
    problem = (
        unreadable(record, "parent_tool_use_id", *OPTIONAL_TEXT)
        or unreadable(record, "session_id", *OPTIONAL_TEXT)
        or unreadable(record, "message", dict)
    )
    message = record.get("message") or {}
    problem = problem or unreadable(message, "content", list)
    for block in [] if problem else message.get("content") or []:
        if not isinstance(block, dict):
            return "a block of its content is not an object"
        problem = problem or unreadable(block, "type", str)
        if block.get("type") == "text":
            problem = problem or unreadable(block, "text", str)
    return problem


#: The longest reason of the CLI's a refusal passes on to the model.
_REFUSAL_REASON_MAX_CHARS = 400
_TERMINAL_ESCAPE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")


def _refusal(request: dict[str, Any]) -> str:
    """What the model is told when a tool call it made was asked about, which nobody can answer.

    In bypass permissions mode 2.1.337 still asks about some calls, such as a dangerous
    ``rm``; its reason, cleaned of terminal escapes and bounded, lets the model narrow it.
    """
    reason = request.get("decision_reason")
    if isinstance(reason, str):
        reason = _TERMINAL_ESCAPE.sub("", reason)
        reason = " ".join("".join(c if c.isprintable() else " " for c in reason).split())
        if len(reason) > _REFUSAL_REASON_MAX_CHARS:
            reason = reason[: _REFUSAL_REASON_MAX_CHARS - 1].rstrip() + "…"
        if reason:
            return (
                f"Refused: {reason.rstrip('.')}. Nobody can approve this in this session; "
                "use a narrower command, or ask the user in chat."
            )
    return "This interaction is unavailable. Ask the user in chat instead."


#: What the id of a ``stop_task`` request starts with.
_STOP_REQUEST = "stop-"


def _answers_stop_task(record: dict[str, Any]) -> bool:
    """Whether this record is Claude's reply to a ``stop_task`` request."""
    response = record.get("response")
    return (
        record.get("type") == "control_response"
        and isinstance(response, dict)
        and str(response.get("request_id")).startswith(_STOP_REQUEST)
    )


def _control_receipt(record: dict[str, Any]) -> dict[str, Any]:
    """What a ``control_response`` says beside that the request succeeded."""
    response = record.get("response")
    receipt = response.get("response") if isinstance(response, dict) else None
    return receipt if isinstance(receipt, dict) else {}


#: A line by which Claude says that it has read messages, and those messages.
Replay = tuple[str, list[PendingInput]]

#: Begins the id of a request that withdraws a message, and the message's own id follows.
_WITHDRAW = "withdraw-"


def _echoed_messages(written: list[PendingInput], echo: str) -> list[PendingInput]:
    """The messages of ``written`` that one echo carries, in their order.

    The longest is matched first and used up: one message may contain another's text.
    """
    found: list[PendingInput] = []
    for pending in sorted(written, key=lambda pending: len(pending.text), reverse=True):
        if pending.text in echo:
            echo = echo.replace(pending.text, "\0", 1)
            found.append(pending)
    return [pending for pending in written if pending in found]


#: The CLI's config when the member has no directory of its own: on the state mount, so
#: sessions survive the container.
CLAUDE_STATE_CONFIG_DIR = f"{STATE_MOUNT_TARGET}/claude"


def _login_refused(record: dict[str, Any]) -> Literal["over", "refused"] | None:
    """Whether an answer of Claude's says that its own login was refused (2.1.337), and for good.

    Claude reports every 401 and 403 of its vendor as ``authentication_failed``. A login that the
    vendor refused to renew has no status; one it could not ask about is sent as it is, and is a
    401. A 403 is about what the account may do, a region or a proxy, unless Claude names the
    token. What a tool or an MCP server was refused is that tool's result, never one of these.
    """
    if record.get("error") != "authentication_failed":
        return None
    status = record.get("api_error_status")
    if status is None or record.get("api_error") == "token_revoked":
        return "over"
    return "refused" if status == 401 else None


def _conversation_gone(record: dict[str, Any]) -> bool:
    """Whether a result says that the CLI found no file of the session it was to resume."""
    errors = record.get("errors")
    return record.get("type") == "result" and any(
        str(error).startswith("No conversation found with session ID")
        for error in (errors if isinstance(errors, list) else [])
    )


class ClaudeCodeLiveTurn(HarnessTurn[ClaudeCodeRuntime]):
    """One turn on a resident process: borrows the shared stdout, ends as ``claude -p`` would."""

    def __init__(
        self, session: ClaudeCodeLiveSession, process: SandboxProcess, *, prompt: str = ""
    ) -> None:
        super().__init__(session, process)
        self._session: ClaudeCodeLiveSession = session
        self._prompt = prompt
        #: Names the prompt to the CLI, and the last thing it said of it (``queued``,
        #: ``started``, ``completed``): ``None`` until it says something.
        self.prompt_id = str(uuid.uuid4())
        self._prompt_state: str | None = None
        #: Whether the Stop of this turn ended another, while the prompt was queued.
        self._stop_missed = False
        self._saw_result = False
        self._error_result = False
        #: What Claude's last answer says of its own login, when that was refused.
        self._login_refused: Literal["over", "refused"] | None = None
        self._saw_api_retry = False
        #: How often in a row the provider refused the current request of an agent with a 401,
        #: by the agent's id, whether that ended the turn, and whether the owner was told.
        self._key_refusals: dict[str, int] = {}
        self._key_refused = False
        self._key_refused_told = False
        #: Whether the line being normalized settles the turn, while ``raw_lines`` pumps it.
        self._result_boundary_settles: bool | None = None
        self._prompt_read = False
        self._answered = False
        self._background = BackgroundWork(session._claude_tasks)
        #: Whether the turn's end had Claude stop tasks, whose events it may still answer.
        self._stopped_tasks = False
        #: The background tasks that earlier turns started.
        self._earlier_tasks = frozenset(session._claude_tasks.known)
        #: Tool calls with no result yet. Claude folds a message written while one is running
        #: into this turn's next model request; at any other moment it opens another turn.
        self._open_tool_uses: set[str] = set()
        #: The tool calls of this turn's agents that have no result yet, by the agent's own call.
        self._agent_calls: dict[str, set[str]] = {}
        #: Messages the owner sent into this turn: held until the model next calls a tool,
        #: then written, then taken once the CLI echoes them.
        self._held: list[PendingInput] = []
        self._written: list[PendingInput] = []
        #: The messages that the line just yielded says were taken, once the turn has settled.
        self._taken_late: list[PendingInput] = []
        #: The ids of the messages taken this turn, so a replay whose answer was lost is not
        #: written to the CLI a second time.
        self._input_receipts: set[str] = set()
        #: Set when the stream reaches the result: nothing is taken after it.
        self._input_closed = False
        self._input_lock = threading.Lock()

    def event_for_line(self, line: str) -> HarnessEvent:
        """Preserve terminal failure independently of the resident process exit."""
        # The wire record, since the runtime deduplicates what it reports.
        record = self._background.read(line)[0]
        if record is not None and not record.get("parent_tool_use_id"):
            self._require_session(record)
        if record is not None:
            if record.get("type") == "user" and record.get("isReplay"):
                # The CLI echoing a user message it just read.
                return HarnessEvent(LINE, raw_line=line)
            self._track_questions(record)
            self._track_tool_calls(record)
        problem = _unreadable_answer(record or {})
        if problem is not None:
            # Read on: the turn fails at the result Claude ends it with.
            self._error_result = True
            return HarnessEvent(ERROR, {"text": unreadable_text(problem)}, raw_line=line)
        parse = super().event_for_line
        (event,) = events_or_raw_line(
            line,
            lambda: [parse(line)],
            only_reports=lambda: _only_reports(record),
            runtime=self._runtime.name,
        )
        event = self._session.usage.count(record, event)
        if record is not None:
            if record.get("type") == "system" and record.get("subtype") == "api_retry":
                self._saw_api_retry = True
                self._note_key_refusal("", record)
            elif isinstance(retry := record.get("subagent_retry"), dict):
                self._note_key_refusal(str(retry.get("agent_id")), retry)
            elif record.get("type") == "assistant":
                for agent in list(self._key_refusals):
                    self._forget_key_refusals(agent)
            if self._key_refused:
                event = self._refused_key_event(record, event)
            if record.get("type") == "assistant" and not record.get("parent_tool_use_id"):
                self._login_refused = _login_refused(record)
            if record.get("type") == "result":
                event = self._result_event(event)
        return event

    def _require_session(self, record: dict[str, Any]) -> None:
        """Refuse an answer from another session than the chat's, or that its file is gone.

        It comes before the normalizer overwrites its saved id or exposes the answer.
        """
        resumed = self._session._resume_session_id
        session_id = record.get("session_id")
        observed = session_id.strip() if isinstance(session_id, str) else ""
        expected = self._runtime.session_id or resumed
        if (observed and expected and observed != expected) or (
            resumed and _conversation_gone(record)
        ):
            raise session_gone(self._runtime.name)

    def _result_event(self, event: HarnessEvent) -> HarnessEvent:
        """``event`` of a result, with what this turn knows about it."""
        failed = event.event_type == ERROR
        self._note_result(failed=failed)
        if failed and self._login_refused and self._session.on_subscription:
            kept = self._session._context.keeps_sign_in
            over = self._login_refused == "over"
            event = refused_sign_in(event, self._runtime.name, kept=kept, over=over)
        if self._result_boundary_settles is False:
            # The page would otherwise show the run as finishing while it goes on.
            event = replace(event, payload={**event.payload, "settles_turn": False})
        return event

    def _refused_key_event(self, record: dict[str, Any], event: HarnessEvent) -> HarnessEvent:
        """``event`` in a turn ended because its key is refused, which Claude reports as stopped."""
        kind = record.get("type")
        # The answer to the interrupt settles the turn when only agents were still at work, and a
        # result may follow it.
        if kind == "result" or self._result_boundary_settles:
            if self._key_refused_told:
                return HarnessEvent(LINE, raw_line=event.raw_line)
            self._key_refused_told = True
            payload = {**event.payload, "text": KEY_REFUSED_TEXT}
            return replace(event, event_type=ERROR, payload=payload)
        if kind == "user" and event.event_type == LIFECYCLE:
            return HarnessEvent(LINE, raw_line=event.raw_line)  # "Request interrupted by user".
        return event

    def _note_key_refusal(self, agent: str, retry: dict[str, Any]) -> None:
        """End the turn once the provider has refused its owner's key several times in a row.

        The CLI retries a 401 as it does a busy provider, for six minutes. It can renew a vendor
        sign-in meanwhile, but not a key, and one 401 may be the provider's own mistake.
        A provided connection's 401 is not its provider's, which the model relay keeps.
        """
        if not self._session.on_owner_key:
            return
        attempt = retry.get("attempt")
        if retry.get("error_status") != 401 or not isinstance(attempt, int):
            self._forget_key_refusals(agent)
            return
        # Several requests may be refused at once, each for the first time.
        refusals = min(self._key_refusals.get(agent, 0) + 1, attempt)
        self.ids_held.hold_new(agent, self._key_refusals)
        self._key_refusals[agent] = refusals
        if refusals < KEY_REFUSALS or not self._begin_cancel():
            return
        self._key_refused = self._saw_api_retry = True
        with contextlib.suppress(OSError, DriverError):
            self._send_interrupt()

    def _forget_key_refusals(self, agent: str) -> None:
        if self._key_refusals.pop(agent, None) is not None:
            self.ids_held.release(agent)

    def _note_result(self, *, failed: bool) -> None:
        """Keep a failure of this turn for :meth:`wait`: the process survives an API failure.

        A result that comes before the prompt was answered ends a turn Claude opened by
        itself, about a background task that finished between turns. Its failure is not this
        turn's, and the CLI's message about it is not part of this turn's answer.
        """
        if self._answered:
            self._error_result = self._error_result or failed
            return
        if failed:
            self._final_messages.clear()
        self._error_result = False

    def _settles(self, line: str) -> bool:
        """Whether this line ends the turn, as the one-shot CLI's run would end.

        Not while a background agent is running, nor before Claude has answered a finished
        background task (:mod:`.background`). A notification turn left by a task that
        finished between turns does not end it before the prompt was answered either.
        """
        record, text, read = self._background.read(line)
        if record is None:
            return False
        require_readable(record)
        if self._follow_withdrawal(record):
            return False
        kind = record.get("type")
        self._follow_prompt(record)
        self._follow_agent_calls(record)
        if read is not None:
            self._background.observe_read(read)
        elif text is not None:
            self._prompt_read = self._prompt_read or self._is_prompt(record, text)
        if kind == "system" and not record.get("parent_tool_use_id"):
            self._background.observe_system(record)
        elif kind == "assistant":
            self._session._claude_tasks.observe_calls(record)
        if kind == "control_response" and self._cancelled and self._answered:
            # An interrupt stops the background agents and opens no turn.
            if self._background.running_agents or self._background.unlisted:
                self._session.retire_after_turn = True
            return True
        if kind != "result":
            return False
        foreign = is_task_notification(record) or self._prompt_waits
        self._answered = self._answered or not foreign or self._prompt_read
        if not self._answered:
            return False
        if self._background.unlisted is not None and not self._cancelled:
            # An agent may be at work, and no later line need say that it is not.
            raise UnreadableLine(unreadable_text(self._background.unlisted))
        if self._background.running_agents:
            return False
        return self._cancelled or not self._background.unanswered

    def _is_prompt(self, record: dict[str, Any], text: str) -> bool:
        """Whether this replay is the prompt's, whose text the CLI trims and may join to others.

        Only a CLI that gives a replay no id leaves the text to tell.
        """
        if record.get("uuid"):
            return bool(record["uuid"] == self.prompt_id)
        return bool(self._prompt) and self._prompt in text

    def _follow_prompt(self, record: dict[str, Any]) -> None:
        """Keep what the CLI says of the prompt, and pass a Stop on to a prompt it held back.

        An interrupt ends the turn that is running. When that is one Claude opened by itself,
        the prompt runs next all the same, so it is interrupted as it starts.
        """
        if record.get("type") == "command_lifecycle":
            self._session.reports_prompts = True
            if record.get("command_uuid") != self.prompt_id:
                return
            self._prompt_state = str(record.get("state"))
            if self._prompt_state == "started" and self._stop_missed:
                self._stop_missed = False
                with contextlib.suppress(OSError, DriverError):
                    self._session.interrupt_turn(None)
        elif record.get("type") == "control_response" and self._cancelled:
            answer = _control_receipt(record).get("still_queued")
            self._stop_missed = isinstance(answer, list) and self.prompt_id in answer

    def _follow_withdrawal(self, record: dict[str, Any]) -> bool:
        """Drop a message the CLI gave back; whether ``record`` answers such a request."""
        with self._input_lock:
            left = self._session.after_withdrawal(self._written, record)
            if left is None:
                return False
            self._written = left
        return True

    def _follow_agent_calls(self, record: dict[str, Any]) -> None:
        """Keep which tool calls of agents have no result yet.

        A foreground agent that a Stop ended writes none for the calls it had open, only the
        result of its own call. Before a Stop that result may be a background agent's, which
        says that it was launched and can come after its first calls, so it ends none of them.
        """
        message = record.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        agent = record.get("parent_tool_use_id")
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use" and agent:
                call_id = str(block.get("id"))
                self.ids_held.hold_new(str(agent), self._agent_calls)
                calls = self._agent_calls.setdefault(str(agent), set())
                self.ids_held.hold_new(call_id, calls)
                calls.add(call_id)
            elif block.get("type") == "tool_result":
                ended = [str(block.get("tool_use_id"))]
                self._agent_calls.get(str(agent), set()).discard(ended[0])
                while self._cancelled and ended:
                    ended.extend(self._agent_calls.pop(ended.pop(), ()))

    @property
    def _prompt_waits(self) -> bool:
        """Whether the CLI has yet to start on the prompt, so that a result is not its answer.

        Only a CLI that reports on prompts can say so: with any other, every result counts.
        """
        if self._prompt_state is None:
            return self._session.reports_prompts
        return self._prompt_state == "queued"

    def raw_lines(self) -> Iterator[str]:
        """This turn's slice of the shared stream, up to the line that settles it."""
        for line in self._session.shared_lines():
            settles = self._settles(line)
            self._result_boundary_settles = settles
            if settles:
                self._clear_questions()
            yield line
            self._result_boundary_settles = None
            if settles:
                self._saw_result = True
                with self._input_lock:
                    self._input_closed = True
                    self._held.clear()
                    unread, self._written = self._written, []
                stopped = self._cancelled
                if unread:
                    # The CLI is about to answer them as a turn of its own, but they are
                    # the next turn's.
                    replays = self._session.discard_unanswered_turn(unread)
                    if stopped:
                        yield from self._taken_after_all(replays)
                if self._cancelled:
                    yield from self._stopped_agent_calls()
                yield from self._stop_tasks()
                # A process that died right after its result must not linger as a zombie.
                self._process.poll()
                return

    def _taken_after_all(self, replays: list[Replay]) -> Iterator[str]:
        """The replays of the messages that Claude had begun to answer at a Stop.

        The Stop was for that answer too, and the message is in Claude's conversation: as one
        this turn took, the queue does not send it again.
        """
        for line, taken in replays:
            self._taken_late = taken
            yield line
        self._taken_late = []

    def _stopped_agent_calls(self) -> Iterator[str]:
        """What Claude still writes of the agents a Stop ended, until each call has its result.

        It answers the Stop first. Unread, these lines would be the next turn's, and in this
        one the calls would go on for ever.
        """
        deadline = time.monotonic() + CLAUDE_AGENT_CALLS_S
        while any(self._agent_calls.values()):
            try:
                line = self._session.next_line(max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                return
            if line is None:
                return
            record = self._background.read(line)[0] or {}
            if record.get("type") == "system" and not record.get("parent_tool_use_id"):
                if record.get("subtype") == "init":
                    # A turn of Claude's own, for whoever reads next.
                    self._session.give_back(line)
                    return
                self._background.observe_system(record)
            self._follow_agent_calls(record)
            yield line

    def _stop_tasks(self) -> Iterator[str]:
        """Have Claude stop the tasks that end with this turn; the lines it writes meanwhile.

        What a stopped turn started ends with it, and a Monitor with any turn, since its events
        are for a turn that is running. Claude then records each end in this turn, where the
        reaper's kill would make it open a turn of its own to answer a failed command. It may
        still open one, for an event from before the stop: that one is nobody's, and is stopped.
        """
        tasks = self._session._claude_tasks
        left = tasks.running - tasks.monitors
        if self._cancelled:
            left &= self._earlier_tasks
        tasks.left_commands = tasks.left_commands or bool(left)
        if self._saw_api_retry or self._session.retire_after_turn:
            return  # The process closes with this turn, and its tasks with it.
        try:
            asked = {self._session.stop_task(task) for task in sorted(tasks.running - left)}
        except (OSError, DriverError):
            return
        self._stopped_tasks = bool(asked)
        deadline = time.monotonic() + CLAUDE_STOP_TASKS_S
        while asked:
            try:
                line = self._session.next_line(max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                return
            if line is None:
                return
            record = self._background.read(line)[0] or {}
            response = record.get("response")
            if record.get("type") == "system" and not record.get("parent_tool_use_id"):
                self._background.observe_system(record)
                if record.get("subtype") == "init":
                    if self._session.stop_own_turn(line):
                        continue
                    self._session.retire_after_turn = True
                    return
            elif record.get("type") == "control_response" and isinstance(response, dict):
                asked.discard(str(response.get("request_id")))
            yield line

    def commands_left(self) -> CommandsLeft:
        """The commands in the background, unless the turn was stopped or never settled."""
        if not self._saw_result or not self._session._claude_tasks.left_commands:
            return CommandsLeft.NONE
        return CommandsLeft.EARLIER if self._cancelled else CommandsLeft.ALL

    def events_for_line(self, line: str) -> list[HarnessEvent]:
        """The line's event, or the owner's messages the CLI just took.

        The CLI echoes a message when it reads it into the conversation: after the tool it
        was written during, before the model's next request. A task notification's echo is
        never an owner's message.
        """
        record, echoed, notice = self._background.read(line)
        if self._taken_late:
            return [user_message_event(pending, raw_line=line) for pending in self._taken_late]
        if echoed is not None and notice is None:
            with self._input_lock:
                taken = self._session.echoed_messages(self._written, record or {}, echoed)
                self._written = [pending for pending in self._written if pending not in taken]
            if taken:
                return [user_message_event(pending, raw_line=line) for pending in taken]
        return [self.event_for_line(line)]

    def wait(self) -> TurnResult:
        """Settle this turn without waiting for the resident process to die."""
        if self._result is None:
            if not self._cancelled and not self._saw_result:
                for line in self.raw_lines():
                    self.events_for_line(line)
            # A stream ending without a result is a mid-turn death even if its code was zero.
            exit_code = int(self._error_result) if self._saw_result else self._process.wait() or 1
            self._result = replace(
                self._build_result(exit_code), native_turn_settled=self._saw_result
            )
            if self._key_refused:
                self._result = replace(self._result, status="failed", exit_code=1)
            self._clear_questions()
            self._session.turn_finished()
        return self._result

    def interrupt(self) -> None:
        """Send Claude's control ``interrupt`` without killing the session."""
        if self._begin_cancel():
            self._send_interrupt()

    def _send_interrupt(self) -> None:
        self._clear_questions(invalidate_activation=False)
        with self._input_lock:
            self._held.clear()
            unread = list(self._written)
        try:
            # Never let either request cross into another activation.
            with contextlib.suppress(StaleActivationWrite):
                for pending in unread:
                    self._session.withdraw_message(self, pending)
            with contextlib.suppress(StaleActivationWrite):
                self._session.interrupt_turn(self)
        finally:
            self._session.end_activation(self)

    def _track_questions(self, record: dict[str, Any]) -> None:
        """Hold native questions and plan approval until the turn's owner answers."""
        kind = record.get("type")
        native_id = record.get("request_id")
        if kind == "control_cancel_request" and isinstance(native_id, str):
            self.forget_question(native_id)
            return
        if kind == "result":
            # A non-settling result reports progress for a background task: Claude withdraws
            # a question with an explicit control_cancel_request.
            if self._result_boundary_settles is not False:
                self._clear_questions()
            return
        request = record.get("request")
        if (
            kind != "control_request"
            or not isinstance(native_id, str)
            or not native_id
            or not isinstance(request, dict)
            or request.get("subtype") != "can_use_tool"
        ):
            return
        if record.get(SHORTENED):
            # An approval sends the input back, which is no longer whole.
            message = "The request is too large. Ask the user in chat instead."
            self._reply_permission(native_id, {"behavior": "deny", "message": message})
            return
        original = request.get("input")
        tool_name = request.get("tool_name")
        if tool_name == "ExitPlanMode":
            self._track_plan_approval(native_id, original)
            return
        if tool_name != "AskUserQuestion":
            self._reply_permission(native_id, {"behavior": "deny", "message": _refusal(request)})
            return
        questions = question_choices(
            original.get("questions") if isinstance(original, dict) else None,
            dialect="claude",
        )
        if not questions:
            self._reply_permission(
                native_id,
                {
                    "behavior": "deny",
                    "message": "The question request is invalid. Ask the user in chat instead.",
                },
            )
            return
        assert isinstance(original, dict)
        # Kept as text: decoded, an input can take many times the memory.
        original_input = json.dumps(original)

        def respond(
            answers: dict[str, list[str]],
            reject: bool,
            admission: Callable[[], bool],
        ) -> None:
            response: dict[str, Any] = {
                "behavior": "deny",
                "message": "The user skipped this question.",
            }
            if not reject:
                response = {
                    "behavior": "allow",
                    "updatedInput": {
                        **json.loads(original_input),
                        "answers": {
                            question["question"]: ", ".join(answers[question["id"]])
                            for question in questions
                        },
                    },
                }
            self._reply_permission(native_id, response, admission=admission)

        self.remember_question(native_id, questions, respond, kept=original_input)

    def _track_plan_approval(self, native_id: str, original: Any) -> None:
        """Approve the native mode transition through the existing question channel."""
        if not isinstance(original, dict) or (
            "plan" in original and not isinstance(original["plan"], str)
        ):
            self._reply_permission(
                native_id,
                {
                    "behavior": "deny",
                    "message": "The plan approval request is invalid. Ask the user in chat instead.",
                },
            )
            return
        original_input = json.dumps(original)
        text = "Approve this plan and continue implementation?"
        plan = original.get("plan")
        if isinstance(plan, str) and plan.strip():
            text += "\n\n" + plan
        if len(text) > 10_000:
            suffix = "\n\n[Plan preview truncated.]"
            text = text[: 10_000 - len(suffix)] + suffix
        questions = [
            {
                "id": "0",
                "header": "Plan approval",
                "question": text,
                "multiple": False,
                "options": [
                    {"label": "Approve plan", "description": "Continue with implementation."}
                ],
                "allow_custom": True,
                "kind": "plan_approval",
            }
        ]

        def respond(
            answers: dict[str, list[str]],
            reject: bool,
            admission: Callable[[], bool],
        ) -> None:
            feedback = ", ".join(answers.get("0", [])).strip()
            approved = not reject and feedback == "Approve plan"
            if approved:
                response: dict[str, Any] = {
                    "behavior": "allow",
                    "updatedInput": json.loads(original_input),
                }
            else:
                declined = (
                    "The user declined this plan. Keep planning."
                    if not feedback
                    else f"The user declined this plan: {feedback}"
                )
                response = {"behavior": "deny", "message": declined}
            self._reply_permission(native_id, response, admission=admission)

        self.remember_question(native_id, questions, respond, kept=original_input)

    def _reply_permission(
        self,
        native_id: str,
        response: dict[str, Any],
        *,
        admission: Callable[[], bool] | None = None,
    ) -> None:
        self._session._write_line(
            json.dumps(
                {
                    "type": "control_response",
                    "response": {
                        "subtype": "success",
                        "request_id": native_id,
                        "response": response,
                    },
                }
            ),
            activation=self,
            admission=admission,
        )

    def _track_tool_calls(self, record: dict[str, Any]) -> None:
        """Keep the set of this turn's tool calls that are still running, subagents' included."""
        kind = record.get("type")
        if kind == "result":
            with self._input_lock:
                self._open_tool_uses.clear()
                if self._answered:
                    self._input_closed = True
                    # Never written: they go as the next turn.
                    self._held.clear()
            return
        message = record.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not one_of(kind, {"assistant", "user"}) or not isinstance(content, list):
            return
        release: list[PendingInput] = []
        with self._input_lock:
            for block in content:
                if not isinstance(block, dict):
                    continue
                if kind == "assistant" and block.get("type") == "tool_use" and block.get("id"):
                    self.ids_held.hold_new(str(block["id"]), self._open_tool_uses)
                    self._open_tool_uses.add(str(block["id"]))
                elif kind == "user" and block.get("type") == "tool_result":
                    self._open_tool_uses.discard(str(block.get("tool_use_id") or ""))
            if self._open_tool_uses and self._held:
                # The CLI reads what is written now before the model's next step.
                release, self._held = self._held, []
                self._written.extend(release)
        for pending in release:
            self._write_input(pending)

    def _write_input(self, pending: PendingInput) -> bool:
        """Write one held message; one the CLI cannot take goes as the next turn."""
        try:
            self._session.send_to_turn(self, pending)
        except (OSError, DriverError):
            with self._input_lock:
                if pending in self._written:
                    self._written.remove(pending)
                self._input_receipts.discard(pending.message_id)
            return False
        return True

    def inject(self, text: str, *, message_id: str) -> InputOutcome:
        """Take the owner's message for the model's next step before a tool call.

        Written while a tool call runs, Claude puts it in the same turn's next model request.
        So it is written now if a tool is running, and otherwise held until the model calls
        one; a turn that answers without another call never writes it, and it goes as the
        next turn.
        """
        pending = PendingInput(message_id, text)
        with self._input_lock:
            if self._cancelled or self._input_closed or self._result is not None:
                return InputOutcome(False, INPUT_TURN_ENDED)
            if message_id in self._input_receipts:
                return InputOutcome(True)
            self._input_receipts.add(message_id)
            if not self._open_tool_uses:
                self._held.append(pending)
                return InputOutcome(True)
            self._written.append(pending)
        if not self._write_input(pending):
            return InputOutcome(False, INPUT_PROCESS_GONE)
        return InputOutcome(True)


class _UnansweredTurn:
    """The turn Claude opens by itself for messages it read too late, or for a finished task."""

    def __init__(self, session: ClaudeCodeLiveSession, unread: list[PendingInput]) -> None:
        self._session = session
        self._waiting = unread
        self._background = BackgroundWork(session._claude_tasks)
        self._deadline = time.monotonic() + CLAUDE_UNANSWERED_START_S
        self._interrupted = self._acknowledged = self._noticed = False
        #: What the turn says of background tasks, for whoever reads next: another command
        #: may end meanwhile.
        self._kept: list[str] = []
        self._held = HeldOutput("output before its turn")
        #: The lines by which Claude said that it has read some of the messages.
        self.replays: list[Replay] = []

    def read_to_its_end(self) -> bool:
        """Interrupt and read the turn; whether it was the last.

        It starts at once, with a ``system``/``init`` line. It does not start once a Stop has
        every message back.
        """
        try:
            line = self._session.next_unasked(self._deadline)
            while line is not None and not self._ends_at(line):
                line = self._session.next_unasked(self._deadline)
            if self._interrupted and not self._acknowledged:
                self._read_acknowledgement()
        except queue.Empty:
            return False
        finally:
            self._session.give_back(*self._kept)
        return not self._waiting

    def _ends_at(self, line: str) -> bool:
        read, echoed, notice = self._background.read(line)
        record = read or {}
        kind = record.get("type")
        if self._gives_back(record):
            return not (self._waiting or self._interrupted)
        if notice is not None:
            self._noticed = True
        elif echoed is not None:
            taken = self._session.echoed_messages(self._waiting, record, echoed)
            self._waiting = [pending for pending in self._waiting if pending not in taken]
            self.replays += [(line, taken)] if taken else []
        if not self._interrupted and kind == "system" and record.get("subtype") == "init":
            with contextlib.suppress(DriverError, OSError):
                self._session.interrupt_turn(None)
            self._interrupted = True
            self._deadline = time.monotonic() + CLAUDE_UNANSWERED_END_S
        elif kind == "command_lifecycle" and record.get("state") == "started":
            if record.get("command_uuid") in self._session.sent_messages:
                # It has begun, though the member's prompt hooks may hold its first line back.
                self._deadline = time.monotonic() + CLAUDE_UNANSWERED_END_S
        elif is_task_record(record) or _answers_stop_task(record):
            self._held.hold(line)
            self._kept.append(line)
        elif kind == "control_response":
            self._acknowledged = True
        elif kind == "result":
            # One turn takes every waiting message, except a slash command: Claude runs that
            # as a turn of its own and need not echo it. A turn about a background task that
            # took no message leaves them all to come.
            if not (self.replays or self._noticed or is_task_notification(record)):
                self._waiting = self._waiting[1:]
            return True
        return False

    def _gives_back(self, record: dict[str, Any]) -> bool:
        """Take the answer to a withdrawal, which acknowledges no interrupt."""
        left = self._session.after_withdrawal(self._waiting, record)
        if left is None:
            return False
        self._waiting = left
        return True

    def _read_acknowledgement(self) -> None:
        """Read the interrupt's acknowledgement, which may follow the result."""
        deadline = time.monotonic() + 1.0
        with contextlib.suppress(queue.Empty):
            while line := self._session.next_line(max(0.0, deadline - time.monotonic())):
                record = json_object(line) or {}
                if self._gives_back(record):
                    continue
                if record.get("type") != "control_response" or _answers_stop_task(record):
                    self._kept.append(line)
                return


class ClaudeCodeLiveSession(HarnessSession[ClaudeCodeRuntime]):
    """A stdin-fed multi-turn session: the process survives between turns.

    A live process runs its whole life on its launch credential, so it must be launched on
    the residency's, never on one turn's
    (``tests/external/test_credential_rotation.py``).
    """

    def __init__(
        self,
        driver: LiveDriver[ClaudeCodeRuntime],
        context: LaunchContext,
        *,
        resume_session_id: str | None = None,
    ) -> None:
        super().__init__(driver, context)
        self._resume_session_id = resume_session_id
        if context.spawn_live is None:
            raise DriverError("a live session needs a live-input spawn")
        if context.state_dir is None:
            raise DriverError("a resident session needs a state mount")
        # Hook installation is an observability upgrade and must never cost a turn.
        if context.install_tool_hooks is not None:
            try:
                context.install_tool_hooks(hook_settings())
            except Exception as exc:  # pragma: no cover - defensive degradation
                print(f"tool hooks not installed: {exc}", file=sys.stderr)
        self._lines: Iterator[str] | None = None
        # Reading with a deadline takes a thread that reads stdout from then on. Started only
        # when a turn needs one, which is rare.
        self._stdout: OutputPump[str] | None = None
        self._stdout_ended = False
        self._pushed_back: deque[str] = deque()
        #: The owner's messages written into the latest turn: the id each was sent with, and its own.
        self.sent_messages: dict[str, str] = {}
        #: The texts of those that Claude read too late, by the same ids, the latest turn's first.
        self._unread: dict[str, str] = {}
        self._model: str | None = None
        #: Pinned by the first turn alongside the model; ``None`` is Auto.
        self._reasoning_effort: str | None = None
        self._live_turn: ClaudeCodeLiveTurn | None = None
        #: Whether the CLI has reported on a prompt (``command_lifecycle``).
        self.reports_prompts = False
        # Claude's background tasks across turns.
        self._claude_tasks = SessionTasks()
        self.usage = SessionUsage(resumed=resume_session_id is not None)
        # Reads stdout between turns, while a command left in the background can end.
        self._idle_reader: threading.Thread | None = None
        self._idle_over = threading.Event()
        # Whether that reader has given the process up, and whether it may no longer do so.
        self._given_up = self._reserved = False
        # When a prompt that waits for the process stops waiting for that reader.
        self._handover_by = math.inf
        self._idle_choice = threading.Lock()

    @property
    def saved_session_id(self) -> str | None:
        """Named with the first prompt; a resume of a session without it is refused."""
        return self.runtime.session_id

    def _write_line(
        self,
        line: str,
        *,
        activation: ClaudeCodeLiveTurn | None = None,
        activate: bool = False,
        end_activation: bool = False,
        allow_ended_activation: bool = False,
        admission: Callable[[], bool] | None = None,
    ) -> None:
        if self._process is None or self._input_writer is None:
            raise DriverError("Claude resident process is not started")
        self._input_writer.write(
            line,
            activation=activation,
            activate=activate,
            end_activation=end_activation,
            allow_ended_activation=allow_ended_activation,
            admission=admission,
        )

    def end_activation(self, turn: HarnessTurn[Any]) -> None:
        """Fence writes queued by ``turn`` before another prompt is admitted."""
        if self._input_writer is not None:
            self._input_writer.end_activation(turn)

    def send_to_turn(self, turn: ClaudeCodeLiveTurn, pending: PendingInput) -> None:
        """Write one more user message to the running process (see ``inject``)."""
        if self._process is None or not self.process_alive():
            raise DriverError("Claude resident process is not alive")
        # A new id each time: a message that came back to the queue may be sent again.
        sent_as = id_in_turn()
        self.sent_messages[sent_as] = pending.message_id
        self._write_line(
            self.runtime.user_message_line(pending.text, message_id=sent_as), activation=turn
        )

    def withdraw_message(self, turn: ClaudeCodeLiveTurn, pending: PendingInput) -> None:
        """Ask for a message back that Claude has not read, before the turn is interrupted.

        Claude would open a turn of its own to answer it, and that turn stays in the session's
        history, where a fork counts it, although the message is the platform's next turn.
        """
        for sent_as, message_id in list(self.sent_messages.items()):
            if message_id == pending.message_id:
                request = {"subtype": "cancel_async_message", "message_uuid": sent_as}
                record = {
                    "type": "control_request",
                    "request_id": f"{_WITHDRAW}{sent_as}",
                    "request": request,
                }
                self._write_line(json.dumps(record, separators=(",", ":")), activation=turn)

    def echoed_messages(
        self, waiting: list[PendingInput], record: dict[str, Any], echo: str
    ) -> list[PendingInput]:
        """The messages of ``waiting`` that the CLI has read, by its replay of one or several.

        The replay has the id of one of them, whose text the CLI may have trimmed.
        """
        named = self.sent_messages.get(str(record.get("uuid")))
        found = _echoed_messages(waiting, echo)
        return [pending for pending in waiting if pending in found or pending.message_id == named]

    def after_withdrawal(
        self, waiting: list[PendingInput], record: dict[str, Any]
    ) -> list[PendingInput] | None:
        """``waiting`` without the message this record gives back; ``None`` for any other record.

        A message the CLI does not give back is in the conversation, or opens a turn of its own.
        """
        response = record.get("response") if record.get("type") == "control_response" else None
        request = str(response.get("request_id")) if isinstance(response, dict) else ""
        if not request.startswith(_WITHDRAW):
            return None
        if _control_receipt(record).get("cancelled") is not True:
            return waiting
        given_back = self.sent_messages.get(request.removeprefix(_WITHDRAW))
        return [pending for pending in waiting if pending.message_id != given_back]

    def next_line(self, timeout: float | None) -> str | None:
        """The next stdout line, ``None`` at its end; ``queue.Empty`` on timeout."""
        if self._pushed_back:
            return self._pushed_back.popleft()
        assert self._lines is not None
        if self._stdout_ended:
            return None
        if self._stdout is None:
            if timeout is None:
                return next(self._lines, None)
            self._stdout = OutputPump(
                self._lines, name="claude-resident-output", log_ids=self._context.log_ids
            )
        line = self._stdout.get(timeout=timeout)
        if line is None:
            self._stdout_ended = True
        return line

    def shared_lines(self) -> Iterator[str]:
        """The session's single stdout stream, borrowed by the current turn."""
        while True:
            line = self.next_line(None)
            if line is None:
                return
            yield line

    def discard_unanswered_turn(self, unread: list[PendingInput]) -> list[Replay]:
        """Stop the turn Claude opens by itself for ``unread``, the messages it read too late.

        It belongs to nobody: it is interrupted and read to its end. Its messages go as the
        platform's next turns, so the native history holds them twice, once unanswered. A Fork
        does not count that one (:mod:`.late_messages`).

        When the end of such a turn may still come, the process is retired and the next turn
        resumes the session in a new one. Otherwise that end would settle the next turn, and
        every later turn would show the answer to the message before its own. The background
        commands Claude started end with the process, and the new one tells the model so.

        Returns the lines by which Claude said that it had read some of the messages.
        """
        texts = {pending.message_id: pending.text for pending in unread}
        sent = self.sent_messages.items()
        late = {sent_as: texts[own] for sent_as, own in sent if own in texts}
        self._unread = {**late, **self._unread}
        turn = _UnansweredTurn(self, unread)
        if not turn.read_to_its_end():
            self.retire_after_turn = True
        return turn.replays

    def stop_own_turn(self, opening: str) -> bool:
        """Stop the turn Claude opened by itself with the line ``opening``; whether it ended."""
        self.give_back(opening)
        return _UnansweredTurn(self, []).read_to_its_end()

    def give_back(self, *lines: str) -> None:
        """Leave lines that were read to whoever reads next."""
        self._pushed_back.extendleft(reversed(lines))

    def next_unasked(self, deadline: float) -> str | None:
        """The next line of a turn nobody asked for; ``queue.Empty`` when its time is up.

        That is at ``deadline``, or sooner once a prompt waits for the process.
        """
        while True:
            left = min(deadline, self._handover_by) - time.monotonic()
            try:
                return self.next_line(max(0.0, min(left, CLAUDE_IDLE_POLL_S)))
            except queue.Empty:
                if left <= 0:
                    raise

    def _run_idle(self, over: threading.Event) -> None:
        with bind(**self._context.log_ids):
            self._read_idle(over)

    def _read_idle(self, over: threading.Event) -> None:
        """Stop each turn Claude opens by itself between two of the platform's.

        It opens one to answer a command that ended, at whatever time that is. Nobody would
        see that turn or could stop it, and a model connection's relay refuses its requests,
        which would leave Claude retrying them as the next prompt arrives. Claude keeps the
        notice in its conversation, so it answers with the next prompt. Every other line
        waits for the next turn, which records the command's end.
        """
        unread: list[str] = []
        held = HeldOutput("output before its turn")
        try:
            while not over.is_set():
                try:
                    line = self.next_line(CLAUDE_IDLE_POLL_S)
                except queue.Empty:
                    continue
                if line is None:
                    return
                record = json_object(line) or {}
                if record.get("type") == "system" and record.get("subtype") == "init":
                    # The supervisor reuses any process that is alive, so a stuck one ends here.
                    # One that a prompt is to go to stays: that turn's stream knows the late end
                    # of a turn about a task from its own.
                    if not self.stop_own_turn(line) and self._give_up():
                        raise DriverError("a turn that Claude opened by itself did not end")
                else:
                    held.hold(line)
                    unread.append(line)
        except Exception as exc:
            print(f"resident Claude process given up between turns: {exc}", file=sys.stderr)
            self._given_up = True
            if self._process is not None:
                self._process.abandon()
        finally:
            self._pushed_back.extendleft(reversed(unread))

    def _give_up(self) -> bool:
        """Whether the idle process is given up, which one reserved for a turn is not."""
        with self._idle_choice:
            self._given_up = self._given_up or not self._reserved
            return self._given_up

    def reserve(self) -> bool:
        """Keep the process for a turn about to start; whether there is one."""
        with self._idle_choice:
            self._reserved = True
            return self.process_alive()

    def process_alive(self) -> bool:
        """Whether the process still runs and takes another turn."""
        return not self._given_up and super().process_alive()

    @property
    def leaves_commands(self) -> bool:
        """Whether Claude has run a background task, whose processes can outlive it."""
        return bool(self._claude_tasks.known)

    def _end_idle(self) -> None:
        """Take stdout back from the idle reader, once it has ended a turn it is stopping.

        One that does not end soon is left to the next turn's stream.
        """
        self.reserve()
        self._handover_by = time.monotonic() + CLAUDE_HANDOVER_S
        self._idle_over.set()
        if self._idle_reader is not None:
            self._idle_reader.join()
            self._idle_reader = None
        self._handover_by = math.inf

    def start_turn(self, turn_input: TurnInput) -> HarnessTurn[ClaudeCodeRuntime]:
        """Feed one user turn to the resident process, spawning it lazily."""
        if self._closed:
            raise DriverError("session is closed")
        if self._live_turn is not None and self._live_turn._result is None:
            raise DriverError("a turn is already running on this session")
        self._end_idle()
        if self.retire_after_turn:
            raise DriverError("the next turn requires a native session restart")
        self.ensure_started(model=turn_input.model, reasoning_effort=turn_input.reasoning_effort)
        assert self._process is not None
        self.runtime.start_turn()
        self.usage.start_turn()
        self.sent_messages = {}
        turn = ClaudeCodeLiveTurn(self, self._process, prompt=turn_input.prompt)
        turn.prompt_id = id_sent_again(self._unread, turn_input.prompt) or turn.prompt_id
        try:
            self._write_line(
                self.runtime.user_message_line(turn_input.prompt, message_id=turn.prompt_id),
                activation=turn,
                activate=True,
            )
        except OSError as exc:
            # A broken pipe is the resident process having died idle.
            raise DriverError(f"resident process is gone: {exc}") from exc
        except Exception:
            self.end_activation(turn)
            raise
        self._live_turn = turn
        return turn

    def ensure_started(
        self, *, model: str, reasoning_effort: str | None, deadline: float | None = None
    ) -> None:
        """Spawn and probe the resident transport without injecting a prompt.

        The CLI reads its model and effort once, so another needs another process. Nothing
        here waits on the CLI past :data:`CLAUDE_MODELS_S`, so ``deadline`` is not needed.
        """
        del deadline
        if self._closed:
            raise DriverError("session is closed")
        if self._process is None:
            argv, extra_env = self.runtime.prepare_live(
                workdir=self._context.workdir,
                model=model,
                model_base_url=self._context.model_base_url,
                credential=self._context.credential,
                mcp_config=self._context.mcp_config,
                reasoning_effort=reasoning_effort,
                config_dir=self._context.member_config_dir or CLAUDE_STATE_CONFIG_DIR,
                resume_session_id=self._resume_session_id,
                cli_version=self._context.runtime_version,
                context_length=self._context.model_context_length,
            )
            assert self._context.spawn_live is not None
            self._process = self._context.spawn_live(argv, {**self._context.base_env, **extra_env})
            self._input_writer = NativeProcessInput(self._process.write_line, self._process.kill)
            self._process.shorten_line = self.runtime.shorten_line
            self._lines = self._process.lines()
            self._model = model
            self._reasoning_effort = reasoning_effort
            if self._process.poll() is not None:
                raise DriverError("resident process exited during initialization")
            if self.on_subscription:
                self._list_models()
        elif model != self._model:
            raise DriverError(
                f"this resident session runs {self._model!r}; switching to "
                f"{model!r} takes a restart (model_switch=restart)"
            )
        elif reasoning_effort != self._reasoning_effort:
            raise DriverError(
                f"this resident session runs at reasoning effort "
                f"{self._reasoning_effort!r}; switching to "
                f"{reasoning_effort!r} takes a restart "
                "(model_switch=restart)"
            )

    def _list_models(self) -> None:
        """Ask the CLI which models the owner's Claude sign-in offers.

        The answer to the control protocol's ``initialize`` lists them. Every other line read
        meanwhile goes to the first turn, as if unread; no answer in time lists nothing.
        """
        request_id = "list-models"
        try:
            self._write_line(
                json.dumps(
                    {
                        "type": "control_request",
                        "request_id": request_id,
                        "request": {"subtype": "initialize"},
                    },
                    separators=(",", ":"),
                )
            )
        except OSError as exc:
            # The process died as it started.
            raise DriverError(f"resident process is gone: {exc}") from exc
        deadline = time.monotonic() + CLAUDE_MODELS_S
        unread: list[str] = []
        held = HeldOutput("output before its turn")
        with contextlib.suppress(queue.Empty):
            while (remaining := deadline - time.monotonic()) > 0 and (
                line := self.next_line(remaining)
            ) is not None:
                record = json_object(line) or {}
                response = record.get("response")
                if (
                    record.get("type") == "control_response"
                    and isinstance(response, dict)
                    and response.get("request_id") == request_id
                ):
                    answer = response.get("response")
                    models = answer.get("models") if isinstance(answer, dict) else None
                    self.list_models(
                        [
                            entry.get("value")
                            for entry in (models if isinstance(models, list) else [])
                            if isinstance(entry, dict) and entry.get("value") != _DEFAULT_ALIAS
                        ]
                    )
                    break
                held.hold(line)
                unread.append(line)
        self._pushed_back.extend(unread)

    def turn_finished(self) -> None:
        """Retire the process after a turn whose requests were retried; else mind its tasks.

        Claude 2.1.220 can append delayed api_error records after its successful answer, and
        parent the next user message to that error; a resume then loses the answer. EOF
        before the next turn prevents it, and the supervisor resumes the session.
        """
        turn = self._live_turn
        if turn is None or not turn._saw_result:
            return
        if turn._saw_api_retry:
            self.retire_after_turn = True
        if self.retire_after_turn:
            return
        if self._claude_tasks.running or turn._background.unanswered or turn._stopped_tasks:
            self._idle_over = threading.Event()
            self._reserved = False
            reader = threading.Thread(
                target=self._run_idle, args=(self._idle_over,), name="claude-idle", daemon=True
            )
            # Without a thread to spare, a turn Claude opens is left to the next turn's stream.
            with contextlib.suppress(RuntimeError):
                reader.start()
                self._idle_reader = reader

    def stop_task(self, task_id: str) -> str:
        """Ask Claude to stop one background task; the id its answer names."""
        request_id = f"{_STOP_REQUEST}{task_id}"
        self._write_line(
            json.dumps(
                {
                    "type": "control_request",
                    "request_id": request_id,
                    "request": {"subtype": "stop_task", "task_id": task_id},
                },
                separators=(",", ":"),
            )
        )
        return request_id

    def interrupt_turn(self, turn: ClaudeCodeLiveTurn | None) -> None:
        """Interrupt only the active query over the pinned control protocol."""
        if self._process is None or not self.process_alive():
            raise DriverError("Claude resident process is not alive")
        line = json.dumps(
            {
                "type": "control_request",
                "request_id": f"interrupt-{id(turn) if turn is not None else 'unowned'}",
                "request": {"subtype": "interrupt"},
            },
            separators=(",", ":"),
        )
        if turn is None:
            self._write_line(line)
        else:
            self._write_line(
                line,
                activation=turn,
                end_activation=True,
                allow_ended_activation=True,
            )

    def close(self) -> None:
        """End the session: EOF on stdin, the kill backstop, and the reap."""
        if self._closed:
            return
        self._closed = True
        self._idle_over.set()
        if self._stdout is not None:
            # Output flushed after EOF is discarded, so a full pipe forces no kill.
            self._stdout.close(drain=True)
        if self._process is not None:
            if self._input_writer is not None:
                self._input_writer.close_input(self._process.close_stdin)
            else:
                self._process.close_stdin()
            # A result can precede Claude's asynchronous JSONL flush, and killing it at once
            # loses the last assistant message for a later resume.
            if self._live_turn is not None and self._live_turn._result is not None:
                deadline = time.monotonic() + 2.0
                while self._process.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.01)
            if self._process.poll() is None:
                self._process.kill()
            self._process.wait()
