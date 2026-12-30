"""Codex's live session: the pinned app-server's JSON-RPC over one resident process."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from cloud_agent_host.bounded_output import HeldOutput
from cloud_agent_host.cli_connection import ResponsesViaChatUrl, SubscriptionBaseUrl
from cloud_agent_host.cli_events.harness_event import LINE, STARTING_CALL, HarnessEvent
from cloud_agent_host.cli_events.normalized_event import (
    DIFF,
    ERROR,
    LIFECYCLE,
    MESSAGE,
    RAW,
    THINKING,
    TOOL_RESULT,
    TOOL_USE,
    USAGE,
    cut_by_runner,
    one_of,
    raw_payload,
)
from cloud_agent_host.cli_events.stream_deltas import StreamDelta
from cloud_agent_host.cli_events.unreadable_fields import OPTIONAL_TEXT, require, unreadable
from cloud_agent_host.driver_errors import ForkPointTooFar, place_in_history, session_gone
from cloud_agent_host.drivers import (
    INTERRUPT_REQUEST_PREFIX,
    STEER_REQUEST_PREFIX,
    DriverError,
    InputOutcome,
    JsonResidentSession,
    JsonResidentTurn,
    LaunchContext,
    LiveDriver,
    PendingInput,
    TurnInput,
    question_choices,
    user_message_event,
)
from cloud_agent_host.runtimes import MERGED_MCP_SERVER_NAME, CodexRuntime
from cloud_agent_host.runtimes.codex.app_server import (
    HISTORY_SCRIPT,
    NO_ROOM_TEXT,
    OWN_SHORTENING_FAILED_TEXT,
    SHORTENED_TEXT,
    SHORTENING_FAILED_TEXT,
    SHORTENING_STOPPED_TEXT,
    CodexTurnUsage,
    codex_error_text,
    codex_tool_output,
    is_full_context,
    message_turns,
    read_history,
)
from cloud_agent_host.runtimes.codex.moved_connection import (
    REFUSED_TEXT,
    is_unreadable_history,
    refused_argv,
)
from cloud_agent_host.runtimes.codex.open_reasoning import OpenReasoning
from cloud_agent_host.shortened_record import LISTS_CUT, SHORTENED, shortened_payload
from cloud_agent_host.subscription_sign_in import refused_sign_in
from cloud_agent_shared.shared_protocol import (
    INPUT_PROCESS_GONE,
    INPUT_REFUSED,
    INPUT_TURN_ENDED,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from cloud_agent_shared.interrupted_runs import NumberedTurns


#: How long a steer waits for the CLI to say it took the message. Only the turn's
#: own stream reads the reply, so a steer sent before that stream is read never waits.
STEER_REPLY_TIMEOUT_S = 10.0

#: What reading the end of a resumed thread's history may take of the CLI's start.
LAST_TOTAL_TIMEOUT_MS = 5000
#: The most turns Codex 0.174.0 lists at once.
_TURNS_PAGE = 100
#: How long listing them page by page may take, which holds the chat's other requests. The
#: control plane waits 180 seconds for a Fork.
_TURNS_LIST_S = 90.0

#: The item types that are a tool the agent used.
_TOOL_ITEMS = frozenset({"commandExecution", "mcpToolCall"})


def _raw_row(value: dict[str, Any], line: str, owner: dict[str, str]) -> HarnessEvent:
    """An app-server notification stored as it came, marked as its subagent's if it has one."""
    return HarnessEvent(
        RAW,
        raw_payload(line, protocol="codex-app-server", notification=value, **owner),
        raw_line=line,
    )


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _is_request_id(value: Any) -> bool:
    return isinstance(value, (str, int)) and not isinstance(value, bool)


#: How Codex 0.174.0 refuses to resume a thread whose file is not there, or whose beginning is
#: destroyed: it calls a file without one whole line "empty". It opens one damaged further on.
_ROLLOUT_GONE = re.compile(
    r"failed to resolve rollout path .*: file does not exist|no rollout found for thread id"
    r"|rollout at .* is empty|rollout at .* does not start with session metadata"
    r"|failed to read session metadata .*: stream did not contain valid UTF-8",
    re.DOTALL,
)


def _rollout_gone(error: Any) -> bool:
    """Whether an error answering a resume says that the thread's file is gone or destroyed."""
    return bool(_ROLLOUT_GONE.search(str(_mapping(error).get("message") or "")))


@dataclass(frozen=True)
class _Notification:
    """One app-server message that is not an error answer, read once for its handler."""

    line: str
    method: str
    #: The JSON-RPC id, which only a request from Codex carries.
    request_id: Any
    params: dict[str, Any]
    #: ``params.item``, empty when the message carries none.
    item: dict[str, Any]
    item_type: str
    #: What marks another thread's notification as that subagent's.
    owner: dict[str, str]

    @property
    def item_identity(self) -> dict[str, str]:
        """The app-server item's identity, which is no provider message's."""
        return {"native_item_id": str(self.item["id"])} if self.item.get("id") else {}


def _error_answer_event(error: Any, line: str) -> HarnessEvent:
    """A JSON-RPC error answer: ``{code, message}``."""
    message = error.get("message") if isinstance(error, dict) else None
    return HarnessEvent(
        ERROR,
        cut_by_runner({"text": str(message or error), "error": error}, text=2000),
        raw_line=line,
    )


def _turn_error_event(
    note: _Notification, *, shortening: bool, by_itself: bool
) -> HarnessEvent | None:
    """The error that fails the turn; a retried one, or a subagent's, stays raw.

    For a thread that is full or that the provider cannot read, and while the host has it
    shortened, the turn's end says why.
    ``by_itself`` says that Codex was shortening it of its own accord.
    """
    if note.params.get("willRetry") is True or note.owner:
        return None
    error = _mapping(note.params.get("error"))
    if not error.get("message"):
        return None
    if shortening or is_full_context(error) or is_unreadable_history(error):
        return HarnessEvent(LINE, raw_line=note.line)
    text = (OWN_SHORTENING_FAILED_TEXT if by_itself else "") + codex_error_text(error)
    return HarnessEvent(
        ERROR,
        cut_by_runner({"text": text, "error": error}, text=2000),
        raw_line=note.line,
    )


def _login_refused(params: dict[str, Any]) -> bool:
    """Whether an ``error`` notification is about Codex's own login.

    Codex names the kind of each failed model request (0.174.0). What an MCP server or a command
    was refused is an item of the turn, never one of these.
    """
    return _mapping(params.get("error")).get("codexErrorInfo") == "unauthorized"


def _reply_delta_event(
    note: _Notification, turn: JsonResidentTurn[CodexRuntime]
) -> HarnessEvent | None:
    """A piece of the answer being written, batched rather than stored per token."""
    if not note.params.get("itemId"):
        return None
    if note.owner:
        # A subagent's text is not the conversation's answer.
        return HarnessEvent(LINE, raw_line=note.line)
    piece = turn.preview.add(str(note.params["itemId"]), str(note.params.get("delta") or ""))
    if piece is None:
        return HarnessEvent(LINE, raw_line=note.line)
    return HarnessEvent(RAW, piece, raw_line=note.line)


def _hook_event(note: _Notification) -> HarnessEvent | None:
    """A run of the platform's own tool hooks, which is never stored; another hook's stays raw.

    The start of the first one says that its call is about to run. The run's id ends in the
    call's, which may hold a colon itself.
    """
    run = _mapping(note.params.get("run"))
    if run.get("source") != "sessionFlags":
        return None
    payload: dict[str, Any] = {}
    prefix = f"pre-tool-use:{run.get('displayOrder')}:{run.get('sourcePath')}:"
    run_id = run.get("id")
    if note.method == "hook/started" and isinstance(run_id, str) and run_id.startswith(prefix):
        payload[STARTING_CALL] = run_id.removeprefix(prefix)
    return HarnessEvent(LINE, payload, raw_line=note.line)


def _steered_message_event(
    note: _Notification, turn: JsonResidentTurn[CodexRuntime]
) -> HarnessEvent | None:
    """A message sent into the turn, at the item that puts it in the model's history.

    Codex holds an accepted message until the running command or answer ends, and drops it
    when the turn is stopped before that: then no item comes. The item names the id the
    message was sent under, which the turn's own prompt does not have. Its end repeats it.
    """
    message_id = note.item.get("clientId")
    if note.item_type != "userMessage" or not isinstance(message_id, str):
        return None
    pending = turn.take_steer(message_id)
    if pending is None:
        return HarnessEvent(LINE, raw_line=note.line)
    return user_message_event(pending, raw_line=note.line)


def _tool_use_event(
    note: _Notification, turn: JsonResidentTurn[CodexRuntime]
) -> HarnessEvent | None:
    """A command's or an MCP call's first report; its later updates stay raw."""
    item = note.item
    if note.item_type not in _TOOL_ITEMS:
        return None
    item_id = str(item.get("id") or "")
    if (item_id and item_id in turn.reported_tools) or (
        not item_id and note.method == "item/updated"
    ):
        return None
    if item_id:
        turn.note_reported(item_id)
    # An MCP call keeps the tool's own name, which may be "task" or "list_agents": the
    # server is what says it is not Codex's own delegation.
    server = item.get("server") if note.item_type == "mcpToolCall" else None
    return HarnessEvent(
        TOOL_USE,
        {
            "name": item.get("tool") or note.item_type,
            "id": item_id or None,
            "input": item.get("command") or item.get("arguments"),
            **({"mcp_server": server} if isinstance(server, str) and server else {}),
            **note.owner,
        },
        raw_line=note.line,
    )


def _completed_item_event(
    note: _Notification, turn: JsonResidentTurn[CodexRuntime]
) -> HarnessEvent | None:
    """A finished message, piece of reasoning or tool call; other items stay raw."""
    if note.item_type == "agentMessage":
        return _message_event(note, turn)
    if note.item_type == "reasoning":
        summary = note.item.get("summary") or []
        if not isinstance(summary, list):
            return None
        text = "\n".join(str(value) for value in summary)
        return HarnessEvent(
            THINKING,
            cut_by_runner({"text": text, **note.item_identity, **note.owner}, text=4000),
            raw_line=note.line,
        )
    if note.item_type in _TOOL_ITEMS:
        return _tool_result_event(note)
    return None


def _message_event(note: _Notification, turn: JsonResidentTurn[CodexRuntime]) -> HarnessEvent:
    """A whole message, which ends the preview of the conversation's own answer."""
    item = note.item
    preview = {"preview_id": str(item["id"])} if item.get("id") and not note.owner else {}
    if preview:
        turn.preview.finish(preview["preview_id"])
    return HarnessEvent(
        MESSAGE,
        {"text": str(item.get("text") or ""), **note.item_identity, **preview, **note.owner},
        raw_line=note.line,
    )


def _tool_result_event(note: _Notification) -> HarnessEvent:
    """What a finished command or MCP call returned."""
    item = note.item
    exit_code = item.get("exitCode")
    return HarnessEvent(
        TOOL_RESULT,
        cut_by_runner(
            {
                "tool_use_id": item.get("id"),
                "is_error": (isinstance(exit_code, int) and exit_code != 0)
                or bool(item.get("error")),
                "content": codex_tool_output(item),
                "exit_code": exit_code,
                **note.owner,
            },
            content=4000,
        ),
        raw_line=note.line,
    )


def _diff_event(note: _Notification) -> HarnessEvent:
    """The turn's diff so far."""
    return HarnessEvent(
        DIFF,
        cut_by_runner({"text": str(note.params.get("diff") or ""), **note.owner}, text=4000),
        raw_line=note.line,
    )


def _turn_completed_event(note: _Notification, *, shortened: bool) -> HarnessEvent:
    """A turn's end, with its status; a subagent's stays marked as its own.

    The end of a native turn that only ``shortened`` the thread is not stored: the turn it
    belongs to has its own.
    """
    if shortened:
        return HarnessEvent(LINE, raw_line=note.line)
    return HarnessEvent(
        LIFECYCLE,
        {
            "phase": "result",
            "status": _mapping(note.params.get("turn")).get("status"),
            **note.owner,
        },
        raw_line=note.line,
    )


@dataclass(frozen=True)
class _Shortening:
    """Codex summarizing a thread, within the turn whose request no longer fitted the model."""

    turn: JsonResidentTurn[CodexRuntime]
    #: The native turn that failed; the one that shortens the thread has an id of its own.
    failed_turn_id: str | None
    #: Why it failed.
    error: dict[str, Any]
    request_id: str


def _turn_outline(turn: Any) -> dict[str, Any]:
    """What :func:`message_turns` and a fork need of a turn, without its texts."""
    turn = _mapping(turn)
    items = [{"type": item.get("type")} for item in map(_mapping, turn.get("items") or [])]
    # All that ``is_full_context`` reads of an error, whose message may be long.
    error = {"codexErrorInfo": _mapping(turn.get("error")).get("codexErrorInfo")}
    return {"id": turn.get("id"), "error": error, "items": items}


class CodexAppServerSession(JsonResidentSession[CodexRuntime]):
    """Codex app-server, one persisted thread per live process."""

    @property
    def _provider(self) -> str:
        """The provider the thread RPCs name."""
        if isinstance(self._context.model_base_url, SubscriptionBaseUrl):
            return CodexRuntime.SUBSCRIPTION_PROVIDER
        return CodexRuntime.PROVIDER

    def __init__(
        self,
        driver: LiveDriver[CodexRuntime],
        context: LaunchContext,
        *,
        resume_session_id: str | None = None,
    ) -> None:
        super().__init__(driver, context, resume_session_id=resume_session_id)
        # Each subagent thread's spawning call, kept for the process, whose threads
        # outlive any one turn.
        self._agent_calls: dict[str, str] = {}
        #: Counts what is kept of those threads, here and in ``_usage``.
        self._agents_held = HeldOutput("subagents")
        self._usage = CodexTurnUsage(self._agents_held)
        translated = isinstance(context.model_base_url, ResponsesViaChatUrl)
        self._reasoning = OpenReasoning() if translated else None
        #: The latest thread shortened because a turn found it full.
        self._shortening: _Shortening | None = None
        #: Whether the thread was shortened, or too long for it, and no model has answered since.
        self._just_shortened = False
        #: Whether Codex is shortening the thread in the middle of a message's turn.
        self._shortens_by_itself = False
        #: What the owner reads at the end of a turn that found the thread full or unreadable.
        self._full_context: HarnessEvent | None = None
        #: The request that has the home name no connection, once a turn's history was refused,
        #: and that refusal.
        self._disowning: tuple[str, dict[str, Any]] | None = None
        #: Whether the summary of the resumed thread was replaced, until the owner is told.
        self._summary_replaced = False
        #: Whether this process only made a fork, on another connection than the thread's history.
        self._foreign_history = False
        #: Whether Codex has reported a message of the owner's, which it does once it is written.
        self._holds_the_prompt = False

    @property
    def saved_session_id(self) -> str | None:
        """Named once the rollout holds the prompt: Codex resumes one without it as a new thread."""
        return self.runtime.session_id if self._holds_the_prompt else None

    def reserve(self) -> bool:
        """Not for a turn on another connection's history: a new process cleans it first.

        A process that serves turns has tried to. It is kept even if a file could not be cleaned:
        a new one would end the agent's background commands and try the same at every message.
        """
        return not self._foreign_history and super().reserve()

    def take_opening_events(self) -> list[HarnessEvent]:
        """Also say, once, that the agent goes on without the summary of its earlier work."""
        replaced, self._summary_replaced = self._summary_replaced, False
        told = [HarnessEvent(LIFECYCLE, {"phase": "summary_replaced"})] if replaced else []
        return [*super().take_opening_events(), *told]

    def turn_lines(self, turn: JsonResidentTurn[CodexRuntime]) -> Iterator[str]:
        """Yield the turn's lines, and the end of each reasoning item a translated answer left open."""
        for line in super().turn_lines(turn):
            if self._reasoning is not None:
                ended = self._reasoning.ended_before(
                    self.read_line(line) or {}, own_thread=self.runtime.session_id
                )
                if ended is not None:
                    yield ended
            yield line

    def _thread_owner(self, params: dict[str, Any]) -> dict[str, str]:
        """What marks another thread's notification as that subagent's; empty for our own."""
        thread_id = params.get("threadId") or _mapping(params.get("thread")).get("id")
        if not isinstance(thread_id, str) or not thread_id or thread_id == self.runtime.session_id:
            return {}
        owner = {"agent_thread_id": thread_id}
        if thread_id in self._agent_calls:
            owner["parent_tool_use_id"] = self._agent_calls[thread_id]
        return owner

    def _call(
        self,
        label: str,
        method: str,
        params: dict[str, Any],
        *,
        activation: JsonResidentTurn[CodexRuntime] | None = None,
    ) -> dict[str, Any]:
        """Send a request and return its answer, an error included."""
        request_id = self._request_id(label)
        self._write_json(
            {"id": request_id, "method": method, "params": params},
            activation=activation,
            activate=activation is not None,
        )
        return self._read_until(lambda value: value.get("id") == request_id)

    def _result(
        self,
        label: str,
        method: str,
        params: dict[str, Any],
        *,
        activation: JsonResidentTurn[CodexRuntime] | None = None,
    ) -> dict[str, Any]:
        """The result of a :meth:`_call`, whose error is a refusal.

        It says of itself when its lists lost elements to the limit on a line's length.
        """
        return self._result_of(method, self._call(label, method, params, activation=activation))

    @staticmethod
    def _result_of(method: str, answer: dict[str, Any]) -> dict[str, Any]:
        if answer.get("error") is not None:
            raise DriverError(f"Codex {method} failed: {answer['error']}")
        result = _mapping(answer.get("result"))
        return {**result, LISTS_CUT: True} if answer.get(LISTS_CUT) else result

    def _thread_params(self) -> dict[str, Any]:
        config = self.runtime.context_config(self._context.model_context_length)
        return {
            "model": self._model,
            "modelProvider": self._provider,
            "cwd": self._context.workdir,
            "approvalPolicy": "never",
            # The sandbox around the member is the boundary.
            "sandbox": "danger-full-access",
            **({"config": config} if config else {}),
        }

    def _initialize_protocol(self) -> None:
        client = {"name": "hybridinference-cloud-agent", "title": "Cloud Agent", "version": "1"}
        capabilities = {"experimentalApi": True, "requestAttestation": False}
        self._result(
            "initialize", "initialize", {"clientInfo": client, "capabilities": capabilities}
        )
        self._write_json({"method": "initialized"})
        if self.on_subscription:
            self._list_models()

        params = self._thread_params()
        if self._resume_session_id:
            method = "thread/resume"
            params["threadId"] = self._resume_session_id
            # Only the id and the path are read. The answer is one line, and a long chat's
            # messages would pass the limit on a line's length.
            params["excludeTurns"] = True
        else:
            method = "thread/start"
            # The rollout history every fork, clone and path rewrite here reads. From
            # 0.158.0 a thread named no mode is paginated instead; a resumed or forked
            # thread keeps its source's mode.
            params["historyMode"] = "legacy"
        opened = self._call("thread", method, params)
        if self._resume_session_id and _rollout_gone(opened.get("error")):
            raise session_gone(self.runtime.name)
        thread = _mapping(self._result_of(method, opened).get("thread"))
        session_id = thread.get("id")
        if not session_id:
            raise DriverError(f"Codex {method} returned no thread id")
        if self._resume_session_id and session_id != self._resume_session_id:
            raise session_gone(self.runtime.name)
        self.runtime.session_id = str(session_id)
        if self._resume_session_id and thread.get("path"):
            self._read_history(str(session_id), str(thread["path"]))

        if self._context.mcp_config.server_ids:
            status = self._call(
                "mcp-status",
                "mcpServerStatus/list",
                {"threadId": self.runtime.session_id, "detail": "full"},
            )
            inventory = _mapping(status.get("result")).get("data")
            serving = any(
                isinstance(entry, dict)
                and entry.get("name") == MERGED_MCP_SERVER_NAME
                and entry.get("serverInfo")
                for entry in (inventory if isinstance(inventory, list) else [])
            )
            if status.get("error") or not serving:
                raise DriverError("Codex could not initialize the session MCP relay")

    @property
    def _home(self) -> str:
        """The member's Codex home, as the sandbox names it."""
        return str(self._context.session_state_dir or self._context.state_dir)

    def _read_history(self, thread_id: str, history: str) -> None:
        """Have Codex print what its own answer leaves out of a resumed thread.

        The history file moves with the chat to another host and into a checkpoint. Without the
        thread's total, a call Codex repeats before the first new one would count again.
        """
        params = {
            "command": ["python3", "-I", "-c", HISTORY_SCRIPT, history],
            "timeoutMs": LAST_TOTAL_TIMEOUT_MS,
            # As in the thread itself: the sandbox around the member is the boundary.
            "sandboxPolicy": {"type": "dangerFullAccess"},
        }
        done = _mapping(self._call("history", "command/exec", params).get("result"))
        found = read_history(done.get("stdout"))
        self._usage.resumed(thread_id, found.get("total"))
        self._summary_replaced = found.get("summary_replaced") is True
        named, forks_on = found.get("connection"), self._context.forks_on
        self._foreign_history = bool(named and forks_on) and named != forks_on
        # Another model may shorten it further.
        self._just_shortened = found.get("shortened_on") == self._model

    def _list_models(self) -> None:
        """Ask which models the owner's ChatGPT sign-in offers; an error answer lists nothing."""
        entries = _mapping(self._call("models", "model/list", {}).get("result")).get("data")
        self.list_models(
            [
                entry.get("model") or entry.get("id")
                for entry in (entries if isinstance(entries, list) else [])
                if isinstance(entry, dict) and entry.get("hidden") is not True
            ]
        )

    def _start_protocol_turn(
        self, turn_input: TurnInput, turn: JsonResidentTurn[CodexRuntime]
    ) -> None:
        params = {
            "threadId": self.runtime.session_id,
            "input": [{"type": "text", "text": turn_input.prompt}],
            "model": turn_input.model,
            "effort": turn_input.reasoning_effort,
        }
        result = self._result("turn", "turn/start", params, activation=turn)
        turn_id = _mapping(result.get("turn")).get("id")
        if not turn_id:
            raise DriverError("Codex turn/start returned no turn id")
        turn.protocol_turn_id = str(turn_id)

    def line_settles_turn(
        self, line: str, turn: JsonResidentTurn[CodexRuntime]
    ) -> tuple[bool, bool, bool]:
        """Recognize the completion notification for this exact Codex turn.

        A turn that failed because the thread is full settles once the thread is shortened.
        """
        value = self.read_line(line)
        if value is None:
            return False, False, False
        shortening = self._shortening if self._shortens(turn) else None
        if shortening is not None and self._shortening_failed(value, shortening):
            return True, True, True
        if self._disowning is not None and value.get("id") == self._disowning[0]:
            self._end_disowning(value)
            return True, True, True
        require(value, "method", str)
        self._note_answered(value)
        if value.get("method") == "item/tool/requestUserInput":
            require(value, "id", str, int)  # Codex waits for an answer to it.
        if value.get("method") != "turn/completed":
            return False, False, False
        require(value, "params", dict)
        params = _mapping(value.get("params"))
        require(params, "turn", dict)
        completed = _mapping(params.get("turn"))
        require(completed, "id", str)
        if not completed or completed.get("id") != turn.protocol_turn_id:
            return False, False, False
        self._shortens_by_itself = False
        status = str(completed.get("status") or "").lower()
        if shortening is not None:
            if self._disowns_history(_mapping(completed.get("error")), turn):
                return False, False, False
            self._end_shortening(shortening, completed)
            return True, True, True
        full = status == "failed" and is_full_context(completed.get("error"))
        if full and self._makes_room(completed["error"], turn):
            return False, False, False
        if status == "failed" and self._disowns_history(_mapping(completed.get("error")), turn):
            return False, False, False
        return True, status not in {"completed", "interrupted"}, True

    def _disowns_history(self, error: dict[str, Any], turn: JsonResidentTurn[CodexRuntime]) -> bool:
        """Whether the home now says that this connection cannot read the thread's history.

        Codex keeps the history in memory, so the process ends with the turn. The launch for the
        next message cleans the files.
        """
        if not is_unreadable_history(error):
            return False
        request_id = self._request_id("disown")
        params = {
            "command": refused_argv(self._home),
            "timeoutMs": LAST_TOTAL_TIMEOUT_MS,
            "sandboxPolicy": {"type": "dangerFullAccess"},
        }
        try:
            self._write_json(
                {"id": request_id, "method": "command/exec", "params": params}, activation=turn
            )
        except DriverError:  # The process is gone, or the turn was stopped.
            self._report_full(codex_error_text(error), error)
            return False
        self._disowning = (request_id, error)
        self.retire_after_turn = True
        return True

    def _end_disowning(self, answer: dict[str, Any]) -> None:
        """Say at the turn's end what the next message will do."""
        assert self._disowning is not None
        error, self._disowning = self._disowning[1], None
        done = _mapping(answer.get("result")).get("exitCode") == 0
        self._report_full(REFUSED_TEXT if done else codex_error_text(error), error)

    def _shortens(self, turn: JsonResidentTurn[CodexRuntime]) -> bool:
        return self._shortening is not None and self._shortening.turn is turn

    def _ends_shortening(self, note: _Notification, turn: JsonResidentTurn[CodexRuntime]) -> bool:
        """Whether this is the end of shortening the thread, and not of the turn that failed."""
        return (
            self._shortening is not None
            and self._shortening.turn is turn
            and not note.owner
            and _mapping(note.params.get("turn")).get("id") != self._shortening.failed_turn_id
        )

    def _note_answered(self, value: dict[str, Any]) -> None:
        """Remember that the prompt is written, and that a model has answered since a shortening."""
        params = _mapping(value.get("params"))
        method = value.get("method")
        if method not in ("item/started", "item/completed") or self._thread_owner(params):
            return
        kind = _mapping(params.get("item")).get("type")
        if kind != "userMessage":
            self._just_shortened = False
        elif method == "item/completed":
            self._holds_the_prompt = True
        if kind == "contextCompaction":
            self._shortens_by_itself = method == "item/started"

    def _makes_room(self, error: dict[str, Any], turn: JsonResidentTurn[CodexRuntime]) -> bool:
        """Whether Codex now shortens the thread this turn found full.

        A thread that is full again at once is not shortened again for the same message. For the
        next one it is: Codex then cuts the messages that came since.
        """
        if self._just_shortened:
            self._just_shortened = False
            self._report_full(NO_ROOM_TEXT, error)
            return False
        if self._shorten_thread(error, turn):
            return True
        self._report_full(codex_error_text(error), error)
        return False

    def _end_shortening(self, shortening: _Shortening, completed: dict[str, Any]) -> None:
        """Say at the end of the native turn that shortened the thread what came of it."""
        error = _mapping(completed.get("error"))
        done = completed.get("status") == "completed"
        self._just_shortened = done or is_full_context(error)
        if done:
            text = SHORTENED_TEXT
        elif is_full_context(error):
            text = NO_ROOM_TEXT
        elif shortening.turn.cancelled or not error:
            text = SHORTENING_STOPPED_TEXT
        else:
            text = SHORTENING_FAILED_TEXT + codex_error_text(error)
        self._report_full(text, shortening.error)

    def _report_full(self, text: str, error: dict[str, Any]) -> None:
        payload = cut_by_runner({"text": text, "error": error}, text=2000)
        self._full_context = HarnessEvent(ERROR, payload)

    def _shorten_thread(self, error: dict[str, Any], turn: JsonResidentTurn[CodexRuntime]) -> bool:
        """Have Codex summarize a thread the model refused as too long; whether it was asked.

        Codex does not do so itself: it counts the refused request as nothing, so each later
        message would be refused as well. It works within the failed turn, whose credential the
        model request needs and which a Stop can still reach.
        """
        request_id = self._request_id("compact")
        try:
            self._write_json(
                {
                    "id": request_id,
                    "method": "thread/compact/start",
                    "params": {"threadId": self.runtime.session_id},
                },
                activation=turn,
            )
        except DriverError:
            return False  # The process is gone, or the turn was stopped.
        self._shortening = _Shortening(turn, turn.protocol_turn_id, error, request_id)
        return True

    def _shortening_failed(self, value: dict[str, Any], shortening: _Shortening) -> bool:
        """Follow the native turn that shortens the thread; whether Codex refused to start it."""
        turn = shortening.turn
        if value.get("id") == shortening.request_id:
            if value.get("error") is None:
                return False
            why = codex_error_text(_mapping(value["error"]))
            self._report_full(SHORTENING_FAILED_TEXT + why, shortening.error)
            return True
        params = _mapping(value.get("params"))
        started = _mapping(params.get("turn")).get("id")
        if value.get("method") == "turn/started" and started and not self._thread_owner(params):
            turn.protocol_turn_id = str(started)
            if turn.cancelled:
                # The Stop named the turn before this one.
                self.interrupt_turn(turn)
        return False

    def unreadable_answer(
        self, value: dict[str, Any], turn: JsonResidentTurn[CodexRuntime]
    ) -> str | None:
        """A finished item that may be a message of the conversation's own."""
        if value.get("method") != "item/completed":
            return None
        params = value.get("params")
        if not isinstance(params, dict):
            return unreadable(value, "params", dict)
        item = params.get("item")
        if not isinstance(item, dict):
            return unreadable(params, "item", dict)
        if self._thread_owner(params):
            return None  # A subagent's.
        if (problem := unreadable(item, "type", str)) or item.get("type") != "agentMessage":
            return problem
        return unreadable(params, "threadId", *OPTIONAL_TEXT) or unreadable(item, "text", str)

    #: Notifications Codex sends per token (reasoning) or per output chunk (commands):
    #: stored raw, since the trajectory view rebuilds both from them, but merged.
    _STREAM_DELTAS = frozenset(
        {
            "item/reasoning/summaryTextDelta",
            "item/reasoning/textDelta",
            "item/commandExecution/outputDelta",
        }
    )

    def stream_delta(self, line: str, turn: JsonResidentTurn[CodexRuntime]) -> StreamDelta | None:
        """Recognize a reasoning or command-output delta notification."""
        if "Delta" not in line:
            return None
        value = self.read_line(line)
        if value is None or not one_of(value.get("method"), self._STREAM_DELTAS):
            return None
        params = value.get("params")
        if (
            "id" in value
            or value.get("error") is not None
            or not isinstance(params, dict)
            or not params.get("itemId")
            or not isinstance(params.get("delta"), str)
        ):
            return None
        # The thread is part of what is merged, so one merged row never spans two.
        owner = self._thread_owner(params)
        return StreamDelta(
            value,
            ("params", "delta"),
            params["delta"],
            line,
            lambda merged, merged_line: _raw_row(merged, merged_line, owner),
            item=self._stream_item(params, params["itemId"]),
            channel=value["method"],
            part=params.get("summaryIndex", params.get("contentIndex")),
        )

    def _stream_item(self, params: dict[str, Any], item_id: Any) -> str:
        """An item's name among every thread's; a notification may leave out our own thread."""
        return f"{params.get('threadId') or self.runtime.session_id}/{item_id}"

    def ended_item(self, value: dict[str, Any]) -> str | None:
        """The item an ``item/completed`` notification names."""
        if value.get("method") != "item/completed":
            return None
        params = _mapping(value.get("params"))
        return self._stream_item(params, _mapping(params.get("item")).get("id"))

    #: What only reports on the turn; an ``agentMessage`` item is the answer.
    _REPORTS = frozenset(
        {
            "item/agentMessage/delta",
            "thread/tokenUsage/updated",
            "turn/diff/updated",
            "turn/diffUpdated",
        }
    )
    _ITEM_REPORTS = frozenset({"item/started", "item/updated", "item/completed"})
    _REPORTED_ITEMS = _TOOL_ITEMS | {"reasoning", "collabAgentToolCall"}

    def line_only_reports(self, value: dict[str, Any]) -> bool:
        """A usage, diff, preview, reasoning or tool notification; never a request or an answer."""
        if "id" in value or "error" in value:
            return False
        method, params = value.get("method"), value.get("params")
        item = params.get("item") if isinstance(params, dict) else None
        return one_of(method, self._REPORTS) or (
            one_of(method, self._ITEM_REPORTS)
            and isinstance(item, dict)
            and one_of(item.get("type"), self._REPORTED_ITEMS)
        )

    def events_for_protocol_line(
        self, line: str, turn: JsonResidentTurn[CodexRuntime]
    ) -> list[HarnessEvent]:
        """Normalize one line, and say at the turn's end what became of a thread that was full."""
        full, self._full_context = self._full_context, None
        events = super().events_for_protocol_line(line, turn)
        if full is None:
            return events
        return [full, *(event for event in events if event.event_type != ERROR)]

    def event_for_protocol_line(
        self, line: str, turn: JsonResidentTurn[CodexRuntime]
    ) -> HarnessEvent:
        """Normalize one Codex app-server notification for the active turn."""
        value = self.read_line(line)
        if value is None:
            return HarnessEvent(LINE, raw_line=line)
        if value.get("error") is not None:
            return _error_answer_event(value["error"], line)
        params = _mapping(value.get("params"))
        item = _mapping(params.get("item"))
        # Before the owner is read: a spawn item names the thread it starts.
        self._note_spawned_threads(item, turn)
        note = _Notification(
            line=line,
            method=str(value.get("method") or ""),
            request_id=value.get("id"),
            params=params,
            item=item,
            item_type=str(item.get("type") or ""),
            owner=self._thread_owner(params),
        )
        event = self._notification_event(note, turn) or _raw_row(value, line, note.owner)
        if event.event_type == ERROR and self.on_subscription and _login_refused(params):
            event = refused_sign_in(event, self.runtime.name, kept=self._context.keeps_sign_in)
        if value.get(SHORTENED) and event.event_type != LINE:
            return replace(event, payload=shortened_payload(event.payload))
        return event

    def _note_spawned_threads(
        self, item: dict[str, Any], turn: JsonResidentTurn[CodexRuntime]
    ) -> None:
        """Remember which call, in which turn, spawned each thread ``item`` names."""
        if (
            item.get("type") == "collabAgentToolCall"
            and item.get("tool") == "spawnAgent"
            and item.get("id")
        ):
            receivers = item.get("receiverThreadIds")
            for receiver in receivers if isinstance(receivers, list) else []:
                if isinstance(receiver, str) and receiver:
                    if receiver not in self._agent_calls:
                        self._agents_held.hold(receiver + str(item["id"]))
                        self._agent_calls[receiver] = str(item["id"])
                    self._usage.spawned(receiver, turn.protocol_turn_id)

    def _notification_event(
        self, note: _Notification, turn: JsonResidentTurn[CodexRuntime]
    ) -> HarnessEvent | None:
        """The event ``note`` stands for, or ``None`` to store it as it came."""
        match note.method:
            case "thread/tokenUsage/updated":
                if self._usage.restated(note.params):
                    # Stored, it would read as a request this turn made.
                    return HarnessEvent(LINE, raw_line=note.line)
                usage = self._usage.counted(note.params, turn.protocol_turn_id, note.owner)
                return HarnessEvent(USAGE, usage, raw_line=note.line) if usage else None
            case "error":
                return _turn_error_event(
                    note, shortening=self._shortens(turn), by_itself=self._shortens_by_itself
                )
            case "item/tool/requestUserInput":
                self._receive_question(note, turn)
                return None
            case "serverRequest/resolved":
                self._forget_resolved_question(note, turn)
                return None
            case "item/agentMessage/delta":
                return _reply_delta_event(note, turn)
            case "hook/started" | "hook/completed":
                return _hook_event(note)
            case "item/started" | "item/updated":
                return _steered_message_event(note, turn) or _tool_use_event(note, turn)
            case "item/completed":
                return _steered_message_event(note, turn) or _completed_item_event(note, turn)
            case "turn/diff/updated" | "turn/diffUpdated":
                return _diff_event(note)
            case "turn/completed":
                return _turn_completed_event(note, shortened=self._ends_shortening(note, turn))
            case _:
                return None

    def _receive_question(self, note: _Notification, turn: JsonResidentTurn[CodexRuntime]) -> None:
        """Offer the owner a question Codex asks, or refuse one that is not this turn's."""
        native_id = note.request_id
        if not _is_request_id(native_id):
            return
        params = note.params
        questions = question_choices(params.get("questions"), dialect="codex")
        if (
            not questions
            or params.get("threadId") != self.runtime.session_id
            or params.get("turnId") != turn.protocol_turn_id
        ):
            error = {"code": -32602, "message": "Invalid or stale user question request."}
            self._write_json({"id": native_id, "error": error}, activation=turn)
            return

        def respond(
            answers: dict[str, list[str]],
            reject: bool,
            admission: Callable[[], bool],
        ) -> None:
            # The protocol has no reject: an empty answers map skips the question.
            chosen = {} if reject else {key: {"answers": value} for key, value in answers.items()}
            self._write_json(
                {"id": native_id, "result": {"answers": chosen}},
                activation=turn,
                admission=admission,
            )

        turn.remember_question(json.dumps(native_id), questions, respond)

    def _forget_resolved_question(
        self, note: _Notification, turn: JsonResidentTurn[CodexRuntime]
    ) -> None:
        """Drop the question Codex says is resolved, if it was this thread's."""
        if note.params.get("threadId") != self.runtime.session_id:
            return
        native_id = note.params.get("requestId")
        if _is_request_id(native_id):
            turn.forget_question(json.dumps(native_id))

    def inject_input(
        self, turn: JsonResidentTurn[CodexRuntime], pending: PendingInput
    ) -> InputOutcome:
        """Steer the running Codex turn: its next model request carries the text.

        ``turn/steer`` names the turn it expects, so a message never lands in another
        one. The turn's stream reports it taken once the model has it, so an answer that is
        slow to come is not a refusal.
        """
        request_id = self._request_id(STEER_REQUEST_PREFIX)
        reply = turn.expect_reply(request_id)
        sent = self._send_steer(request_id, turn, pending)
        if not sent.accepted:
            turn.forget_reply(request_id)
            return sent
        answer = reply.wait(STEER_REPLY_TIMEOUT_S)
        if answer is None:
            turn.forget_reply(request_id)
            return InputOutcome(True)
        error = answer.get("error")
        if error is None:
            return InputOutcome(True)
        message = str(error.get("message") if isinstance(error, dict) else error)
        # "no active turn to steer", or "expected active turn id `X` but found `Y`".
        if "no active turn" in message or "expected active turn" in message:
            return InputOutcome(False, INPUT_TURN_ENDED)
        return InputOutcome(False, INPUT_REFUSED)

    def inject_unanswered(
        self, turn: JsonResidentTurn[CodexRuntime], pending: PendingInput
    ) -> InputOutcome:
        """Steer the turn without waiting; its stream still reports the message taken."""
        return self._send_steer(self._request_id(STEER_REQUEST_PREFIX), turn, pending)

    def _send_steer(
        self, request_id: str, turn: JsonResidentTurn[CodexRuntime], pending: PendingInput
    ) -> InputOutcome:
        """Write one steer; accepted means only that it was written."""
        if not turn.protocol_turn_id or self._shortens(turn):
            return InputOutcome(False, INPUT_TURN_ENDED)
        turn.expect_steer(pending)
        try:
            self._write_json(
                {
                    "id": request_id,
                    "method": "turn/steer",
                    "params": {
                        "threadId": self.runtime.session_id,
                        "expectedTurnId": turn.protocol_turn_id,
                        "clientUserMessageId": pending.message_id,
                        "input": [{"type": "text", "text": pending.text}],
                    },
                },
                activation=turn,
            )
        except DriverError:
            return InputOutcome(False, INPUT_PROCESS_GONE)
        return InputOutcome(True)

    def interrupt_turn(self, turn: JsonResidentTurn[CodexRuntime]) -> None:
        """Interrupt only the active Codex turn on the resident thread."""
        if not turn.protocol_turn_id:
            raise DriverError("Codex turn id is not available for interrupt")
        self._write_json(
            {
                "id": self._request_id(INTERRUPT_REQUEST_PREFIX),
                "method": "turn/interrupt",
                "params": {
                    "threadId": self.runtime.session_id,
                    "turnId": turn.protocol_turn_id,
                },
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
        """Fork Codex through the requested settled native turn, inclusive.

        Refused if the turn cannot be told from the count of the thread's turns.
        """
        if source_session_id != self.runtime.session_id:
            raise DriverError("Codex fork source no longer matches the live thread")
        if source_native_turn_no < 1:
            raise DriverError("Codex fork turn must be positive")

        read = self._result(
            f"fork-read-{operation_id}",
            "thread/read",
            {"threadId": source_session_id, "includeTurns": True},
        )
        turns = _mapping(read.get("thread")).get("turns")
        cut = bool(read.get(LISTS_CUT))
        if isinstance(turns, list):
            # The last turn of a list that was cut may have lost its items.
            turns = message_turns(turns[:-1] if cut else turns)
        # One more than there should be tells a thread that holds too many.
        wanted = source_native_turn_no if numbered is None else numbered.latest + 1
        if cut and wanted > len(turns or []):
            turns = self._list_turns(source_session_id, operation_id, wanted)
        if numbered is not None and isinstance(turns, list):
            source_native_turn_no = place_in_history(
                source_native_turn_no, prompts=len(turns), numbered=numbered
            )
        if not isinstance(turns, list) or source_native_turn_no > len(turns):
            raise DriverError(
                "Codex native history does not contain the requested fork turn "
                f"({source_native_turn_no} of {len(turns) if isinstance(turns, list) else 0})"
            )
        anchor_id = _mapping(turns[source_native_turn_no - 1]).get("id")
        if not isinstance(anchor_id, str) or not anchor_id:
            raise DriverError("Codex fork turn has no native id")
        params = {
            **self._thread_params(),
            "threadId": source_session_id,
            # Inclusive. Resolved here, since a later fork may rewrite provider ids.
            "lastTurnId": anchor_id,
            # Only the child's id is needed: serializing its history would be slower, and
            # one more way to fail after the child's rollout exists.
            "excludeTurns": True,
        }
        result = self._result(f"fork-{operation_id}", "thread/fork", params)
        child_id = _mapping(result.get("thread")).get("id")
        if not child_id or child_id == source_session_id:
            raise DriverError("Codex thread/fork returned an invalid child id")
        return str(child_id)

    def _list_turns(self, thread_id: str, operation_id: str, count: int) -> list[Any]:
        """The first ``count`` turns that ran a message, or all of a thread that has fewer.

        For a thread whose turns with their items do not fit in one line. Codex reads the whole
        history again for each page: 3,000 turns take about 20 seconds, 10,000 three minutes.
        """
        turns: list[Any] = []
        held = HeldOutput("list of turns")
        kept: list[Any] = []
        cursor: Any = None
        limit = _TURNS_PAGE
        until = time.monotonic() + _TURNS_LIST_S
        while len(kept) < count:
            if time.monotonic() >= until:
                raise ForkPointTooFar
            page = self._result(
                f"fork-list-{operation_id}",
                "thread/turns/list",
                {
                    "threadId": thread_id,
                    "limit": limit,
                    "sortDirection": "asc",
                    # The owner's message and the answer, which tell a turn that ran a message.
                    "itemsView": "summary",
                    **({} if cursor is None else {"cursor": cursor}),
                },
            )
            if page.get(LISTS_CUT) and limit > 1:
                limit //= 2
                continue
            listed, before, cursor = page.get("data"), cursor, page.get("nextCursor")
            for turn in listed if isinstance(listed, list) else []:
                outline = _turn_outline(turn)
                held.hold(json.dumps(outline))
                turns.append(outline)
            kept = message_turns(turns)
            if not listed or cursor in (None, before):
                break
        return kept
