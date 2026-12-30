"""An agent's live session over its Agent Client Protocol (ACP) mode: one resident process.

ACP v1 is JSON-RPC 2.0, one message per line. Each turn is one ``session/prompt``, whose
answer, with the reason the turn stopped, arrives after every ``session/update`` of the
turn. The client offers the agent nothing of its own: it works inside the sandbox by itself.

An update need carry no message id: the answer is whatever ``agent_message_chunk`` text
arrives until the agent does something else, and reasoning likewise. The turn gathers each
block and reports it whole when it ends, previewing the answer as it is written.
"""

from __future__ import annotations

import contextlib
import json
import queue
import secrets
import sys
import time
from typing import TYPE_CHECKING, Any

from cloud_agent_host.bounded_output import HeldOutput
from cloud_agent_host.cli_events.error_pages import without_page
from cloud_agent_host.cli_events.harness_event import LINE, HarnessEvent
from cloud_agent_host.cli_events.normalized_event import (
    ERROR,
    LIFECYCLE,
    MESSAGE,
    RAW,
    THINKING,
    TOOL_RESULT,
    TOOL_USE,
    USAGE,
    _payload_text,
    cut_by_runner,
    one_of,
    sent_whole_chars,
    session_title_payload,
)
from cloud_agent_host.cli_events.unreadable_fields import (
    OPTIONAL_OBJECT,
    OPTIONAL_TEXT,
    require,
    unreadable,
    unreadable_text,
)
from cloud_agent_host.driver_errors import (
    AgentChoiceRefused,
    QuestionWriteRefused,
    StaleActivationWrite,
    session_gone,
)
from cloud_agent_host.drivers import (
    DriverError,
    HarnessTurn,
    JsonResidentSession,
    JsonResidentTurn,
    LaunchContext,
    LiveDriver,
    TurnInput,
)
from cloud_agent_host.runtimes.acp.adapter import AcpRuntime
from cloud_agent_host.runtimes.acp.failures import AUTH_REQUIRED_CODE
from cloud_agent_host.runtimes.acp.own_turns import GrokWork, OwnCalls, SharedOutput
from cloud_agent_host.runtimes.acp.reports import exit_code
from cloud_agent_host.subscription_sign_in import SubscriptionSignInRequired
from cloud_agent_shared.event_payloads import bound_event_payload
from cloud_agent_shared.secret_redaction import SecretRedactor

if TYPE_CHECKING:
    from collections.abc import Iterator

    from cloud_agent_host.container.sandbox import SandboxProcess

#: The ACP version this client speaks.
PROTOCOL_VERSION = 1
CLIENT_CAPABILITIES: dict[str, Any] = {
    "fs": {"readTextFile": False, "writeTextFile": False},
    "terminal": False,
}
METHOD_NOT_FOUND = -32601
#: How much a reasoning block and a tool's output keep.
_THINKING_CHARS = _TOOL_OUTPUT_CHARS = 4000
#: How much a tool call's name keeps: a command's is the command itself.
_TOOL_NAME_CHARS = 200
#: The longest path of a file that a call names; a longer one is no path Linux opens.
_PATH_CHARS = 4096
#: How much reasoning a block gathers: one character past what reaches the runner whole, so
#: a longer block reaches it cut with the truncation notice.
_GATHERED_THINKING_CHARS = sent_whole_chars(_THINKING_CHARS) + 1
#: How much of a JSON-RPC error's message the owner reads.
_ERROR_MESSAGE_CHARS = 500
#: Why a turn stopped, other than finishing or being cancelled, for its owner.
_STOPPED = {
    "max_tokens": "{agent} stopped: the answer reached the model's output limit.",
    "max_turn_requests": "{agent} stopped: the turn reached its limit of model requests.",
    "refusal": "{agent} stopped: the model refused to continue.",
}
#: The permission options allowed, best first: once, so nothing is remembered.
_ALLOW_KINDS = ("allow_once", "allow_always")
#: A vendor that has failed for this long without one answer fails the turn. Grok Build would
#: go on for 23 minutes (1.0.92).
FAILING_S = 5 * 60.0
#: The requests that open an existing session.
_RESUMES = ("session/resume", "session/load")
#: The updates by which an agent shows that it works.
_WORKS = frozenset({"agent_message_chunk", "agent_thought_chunk", "tool_call"})
_CALLS = frozenset({"tool_call", "tool_call_update"})
#: An update of a call that the agent made between two turns is kept whole up to this length.
_KEPT_UPDATE_CHARS = 64_000
#: Why a prompt failed that the agent cancelled and nobody stopped: before it did anything, and
#: later.
_CANCELLED = "it was cancelled before it began. Send the message again."
_CUT_SHORT = "it was cancelled before it finished."
#: How long after stopping a turn of the agent's own its next update has it stopped again.
STOP_AGAIN_S = 1.0
#: A prompt waits until the agent has been quiet for this long after a turn of its own, but no
#: longer than the second.
OWN_TURN_QUIET_S = 0.5
OWN_TURN_END_S = 5.0
#: How long a prompt waits once the agent has read a cancel. Antigravity cancelled a prompt that
#: came at once.
CANCEL_TAKES_S = 0.2
#: No agent has this method, so each answers it with an error, right after what it read before
#: (Grok Build 1.0.92, Muse Code 1.4.25, Antigravity 1.5.25).
CANCEL_READ = "_cloud_agent/cancel_read"
#: How long a prompt waits to hear of the end of the commands that the turn before left.
LEFT_CALLS_END_S = 1.0
#: How long a run waits for Grok to take the result of a subagent that has ended. Grok does so
#: at once, or not at all when an earlier turn took that result too.
TAKES_RESULT_S = 2.0


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


class SessionRefused(DriverError):
    """The agent refused a request made before a turn."""


class AcpTurn(JsonResidentTurn[AcpRuntime]):
    """One prompt turn, and the answer or reasoning block it is gathering."""

    def __init__(self, session: AcpSession, process: SandboxProcess) -> None:
        super().__init__(session, process)
        #: MESSAGE or THINKING while a block is being written, else ``None``.
        self.block_kind: str | None = None
        #: The block's preview id (an answer's) or ``None``.
        self.block_id: str | None = None
        self.block_text: list[str] = []
        self.block_chars = 0
        self.block_held = HeldOutput("answer")
        #: Each tool call's title, for its result; and the calls with results.
        self.tool_names: dict[str, str] = {}
        self.finished_tools: set[str] = set()
        #: The calls of an earlier turn, or of a turn of the agent's own, whose updates still come.
        self.earlier_calls = session.earlier_calls
        #: The prompt's blocks, and whether they were sent once more.
        self.prompt: list[dict[str, str]] = []
        self.sent_again = False
        #: Whether the agent worked on the prompt since it was sent.
        self.worked = False
        #: Since when the vendor has failed without an answer, and why the turn was given up.
        self.failing_since: float | None = None
        self.gave_up = ""
        #: Whether the agent has said that the owner's prompt runs, and has answered it.
        self.begun = self.answered = False
        #: Whether a command of an earlier turn ended during this one.
        self.told_of_earlier = False
        #: The prompt whose updates are shown, and whether a new one began.
        self.shown_prompt: str | None = None
        self.new_prompt = False
        #: The file of a call that the agent named only after the call's use.
        self.tool_files: dict[str, str] = {}
        #: A call that came without its kind, until the next update, which adds it.
        self.unkinded: dict[str, Any] | None = None

    @property
    def stopped(self) -> bool:
        """Whether a Stop has interrupted this turn."""
        return self._cancelled

    @property
    def settled(self) -> bool:
        """Whether the agent answered the prompt, so that its session goes on."""
        return self._saw_native_result

    def flush_events(self) -> list[HarnessEvent]:
        """Show the call that still waits for its kind too."""
        session = self._session
        assert isinstance(session, AcpSession)
        return [*super().flush_events(), *session.held_use(self, "")]


class AcpSession(JsonResidentSession[AcpRuntime]):
    """An agent's ACP mode with an explicit native session id."""

    #: The platform's instructions, until the first prompt of a new session
    #: carries them (an agent that reads none from ``session/new``).
    _instructions_due = ""
    #: The answer's last piece while it reads as the agent's notice that the turn failed: an
    #: error if the prompt's answer comes next, else a piece like the others.
    _notice = ""

    def __init__(
        self,
        driver: LiveDriver[AcpRuntime],
        context: LaunchContext,
        *,
        resume_session_id: str | None = None,
    ) -> None:
        super().__init__(driver, context, resume_session_id=resume_session_id)
        #: The process's output once a turn has ended, read between turns too.
        self._output: SharedOutput | None = None
        #: The turns and subagents of its own that the agent reports (Grok Build).
        self._work = GrokWork()
        #: When the agent last did something by itself between turns, and was last stopped.
        self._own_work_at = self._stopped_at = float("-inf")
        #: How many cancels it was sent between turns, and when it had read the last one;
        #: ``None`` until it has.
        self._cancels = 0
        self._cancel_read_at: float | None = float("-inf")
        #: The calls of the turn before, whose last updates can come during the next.
        self.earlier_calls: set[str] = set()
        #: Those of them that had not ended with it.
        self._left_calls: set[str] = set()
        #: The line by which the agent named its session between turns, for the next turn to tell.
        self._named = ""
        self._own_calls = OwnCalls()
        #: Whether what the agent did between turns has ended the process.
        self._given_up = False

    # -- the process ---------------------------------------------------------

    def _prepare_live(
        self, *, model: str, reasoning_effort: str | None
    ) -> tuple[list[str], dict[str, str]]:
        """The agent's argv, with the member's own home and login dir."""
        return self.runtime.prepare_live(
            workdir=self._context.workdir,
            model=model,
            model_base_url=self._context.model_base_url,
            credential=self._context.credential,
            mcp_config=self._context.mcp_config,
            reasoning_effort=reasoning_effort,
            session_state_dir=self._context.session_state_dir,
            resume_session_id=self._resume_session_id,
            activation_dir=self._context.activation_dir,
            config_dir=self._context.member_config_dir,
            login_dir=self._context.member_login_dir,
        )

    def _new_turn(self) -> AcpTurn:
        assert self._process is not None
        return AcpTurn(self, self._process)

    def _send(self, message: dict[str, Any], **fence: Any) -> None:
        """Write one message; ``fence`` is :meth:`_write_json`'s, for one of a turn's."""
        self._write_json({"jsonrpc": "2.0", **message}, **fence)

    def _call(
        self, method: str, params: dict[str, Any], *, what: str | None = None
    ) -> dict[str, Any]:
        """Send a request outside a turn and return its result; ``what`` names it if refused.

        Notifications that arrive first are setup state or, after ``session/load``, the
        replayed history: dropped. A request the agent makes meanwhile is answered.
        """
        request_id = self._request_id(method.replace("/", "-"))
        self._send({"id": request_id, "method": method, "params": params})
        while True:
            value = self._object(self._next_line())
            if value is None:
                continue
            if "method" in value:
                if "id" in value:
                    self._answer_request(value)
                continue
            if value.get("id") == request_id:
                break
        error = self.runtime.read_error(value.get("error"))
        if error is None:
            return _mapping(value.get("result"))
        if _mapping(error).get("code") == AUTH_REQUIRED_CODE:
            raise self._signed_out()
        if method in _RESUMES and self.runtime.session_gone(_mapping(error)):
            raise session_gone(self.runtime.agent)
        # Masked here: the sandbox manager answers with this error's text, and may cut it again.
        masked = SecretRedactor(self._context.secrets)
        message = masked.head(without_page(_error_text(error)), _ERROR_MESSAGE_CHARS)
        refused = SessionRefused if what is None else AgentChoiceRefused
        raise refused(f"{self.runtime.agent} refused {what or method}: {message}")

    def _initialize_protocol(self) -> None:
        initialized = self._call(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "clientCapabilities": CLIENT_CAPABILITIES,
                "clientInfo": {"name": "cloud-agent", "title": "Cloud Agent", "version": "1"},
            },
        )
        if initialized.get("protocolVersion") != PROTOCOL_VERSION:
            raise DriverError(f"{self.runtime.agent} does not speak ACP version 1")
        capabilities = _mapping(initialized.get("agentCapabilities"))
        params: dict[str, Any] = {"cwd": self._context.workdir, "mcpServers": []}
        # The session keeps its instructions from when it is created: in its system prompt
        # where the agent reads them from ``_meta``, else in its first prompt.
        instructions = self._context.platform_instructions
        meta = self.runtime.session_meta(instructions) if instructions else None
        if self._resume_session_id:
            if meta is not None and self.runtime.meta_on_resume:
                params["_meta"] = meta
            result = self._resume({**params, "sessionId": self._resume_session_id}, capabilities)
            session_id: object = self._resume_session_id
        else:
            if meta is not None:
                params["_meta"] = meta
            result = self._call("session/new", params)
            session_id = result.get("sessionId")
            if instructions and meta is None:
                self._instructions_due = instructions
        if not isinstance(session_id, str) or not session_id:
            raise DriverError(f"{self.runtime.agent} opened no session")
        self.runtime.session_id = session_id
        self.list_models(_offered_models(result))
        self._select_thought_level(self._select_model(result))
        if self._resume_session_id and self.runtime.works_when_resumed:
            self._own_work_at = time.monotonic() - OWN_TURN_QUIET_S
            self._watch_output()

    def _resume(self, params: dict[str, Any], capabilities: dict[str, Any]) -> dict[str, Any]:
        """Open the chat's session again; :class:`NativeSessionGone` if the agent has it no more.

        A refused ``session/resume`` is followed by ``session/load``, which also replays the
        history: only its answer tells a session of Antigravity's that is gone from one that
        could not be read this time (1.5.25).
        """
        methods = []
        if "resume" in _mapping(capabilities.get("sessionCapabilities")):
            methods.append("session/resume")
        if capabilities.get("loadSession") is True:
            methods.append("session/load")
        if not methods:
            raise DriverError(f"{self.runtime.agent} cannot resume its session")
        for method in methods[:-1]:
            with contextlib.suppress(SessionRefused):
                return self._call(method, params)
        return self._call(methods[-1], params)

    def _select_model(self, result: dict[str, Any]) -> list[Any]:
        """Run the turn's model where the session says it runs another one.

        In its model option, or, for an agent whose argv cannot name the model, in the
        models it lists. Returns the session's options as they stand afterwards: another
        model may offer other levels.
        """
        options = _list(result.get("configOptions"))
        if not self._model:
            return options
        option = _config_option(options, "model")
        if option is not None:
            if option.get("currentValue") != self._model:
                changed = self._set_option("the model", option["id"], self._model)
                if isinstance(changed.get("configOptions"), list):
                    options = changed["configOptions"]
            return options
        if self.runtime.model_in_argv:
            return options
        current = _mapping(result.get("models")).get("currentModelId")
        if isinstance(current, str) and current != self._model:
            self._call(
                "session/set_model",
                {"sessionId": self.runtime.session_id, "modelId": self._model},
                what="the model",
            )
        return options

    def _select_thought_level(self, options: list[Any]) -> None:
        """Run the turn at its reasoning level, in the session's thinking-level option.

        At Auto the session runs at whatever level it has. A session with no such option,
        or no such level, fails the turn rather than run at another.
        """
        effort = self._reasoning_effort
        if not effort:
            return
        option = _config_option(options, "thought_level")
        if option is None:
            raise AgentChoiceRefused(
                f"{self.runtime.agent} offers no thinking level for {self._model}"
            )
        value = _level_choice(option, effort)
        if value is None:
            offered = ", ".join(_choice_label(choice) for choice in _choices(option)) or "none"
            raise AgentChoiceRefused(
                f"{self.runtime.agent} offers no {effort} thinking level for {self._model} "
                f"(it offers {offered})"
            )
        if option.get("currentValue") != value:
            self._set_option("the thinking level", option["id"], value)

    def _set_option(self, what: str, option_id: str, value: str) -> dict[str, Any]:
        params = {"sessionId": self.runtime.session_id, "configId": option_id, "value": value}
        return self._call("session/set_config_option", params, what=what)

    def _answer_request(
        self, value: dict[str, Any], turn: AcpTurn | None = None, *, refused: bool = False
    ) -> None:
        """Answer one request of the agent's: allow a permission once, refuse the rest.

        ``refused`` allows nothing. After a Stop the agent still waits for the answer before it
        can end the prompt. ACP has a cancelled prompt's permissions answered ``cancelled``.
        """
        method = value.get("method")
        if method == "session/request_permission":
            choices = {
                option.get("kind"): option.get("optionId")
                for option in _list(_mapping(value.get("params")).get("options"))
                if isinstance(option, dict)
                and isinstance(option.get("kind"), str)
                and isinstance(option.get("optionId"), str)
            }
            chosen = next((choices[kind] for kind in _ALLOW_KINDS if kind in choices), None)
            if refused or (turn is not None and turn.stopped):
                chosen = None
            outcome = (
                {"outcome": "selected", "optionId": chosen} if chosen else {"outcome": "cancelled"}
            )
            answer: dict[str, Any] = {"result": {"outcome": outcome}}
        else:
            message = f"{method} is not offered by this client"
            answer = {"error": {"code": METHOD_NOT_FOUND, "message": message}}
        self._send({"id": value.get("id"), **answer}, activation=turn, allow_ended_activation=True)

    # -- between turns -------------------------------------------------------

    def turn_finished(self) -> None:
        """Watch the agent until the next turn, and end what it still does for this one."""
        turn = self._live_turn
        if not isinstance(turn, AcpTurn) or not turn.settled or not self.process_alive():
            return
        self.earlier_calls = set(turn.reported_tools)
        # Muse Code answers the end of an earlier command in a turn of its own, right after this.
        self._own_work_at = time.monotonic() if turn.told_of_earlier else float("-inf")
        self._left_calls = turn.reported_tools - turn.finished_tools
        self._watch_output()
        if self._work.goes_on or self._work.own_prompt is not None:
            self._stop_own_work()

    def start_turn(self, turn_input: TurnInput) -> HarnessTurn[AcpRuntime]:
        """Take the output back, once a turn of the agent's own that was stopped has ended."""
        self.ensure_started(model=turn_input.model, reasoning_effort=turn_input.reasoning_effort)
        if self._output is not None:
            began = time.monotonic()
            while not self._is_quiet(waited=time.monotonic() - began):
                time.sleep(0.02)
            if self._own_work_at > float("-inf"):
                # A turn of the agent's own is silent until the vendor's first token.
                self._stop_own_work()
            self._take_output(max(began + OWN_TURN_END_S, time.monotonic() + CANCEL_TAKES_S))
        # What the turn before left was stopped with it.
        self._work.clear()
        return super().start_turn(turn_input)

    def _take_output(self, until: float) -> None:
        """Take the output back for a turn once the last cancel has had its time.

        What the agent did since can have needed another one.
        """
        assert self._output is not None
        while True:
            while not self._cancel_done() and time.monotonic() < until:
                time.sleep(0.01)
            self._output.watch(False)
            if self._cancel_done() or time.monotonic() >= until:
                return
            self._output.watch(True)

    def _cancel_done(self) -> bool:
        """Whether the agent has read the last cancel and has had its time to act on it."""
        read_at = self._cancel_read_at
        return read_at is not None and time.monotonic() >= read_at + CANCEL_TAKES_S

    def _is_quiet(self, waited: float) -> bool:
        """Whether a prompt that has ``waited`` can go to the agent.

        One sent as the agent hears that its command ended would run behind the turn it starts
        for that, and Muse Code and Antigravity do not tell the two apart.
        """
        if self._left_calls and waited < LEFT_CALLS_END_S:
            return False
        quiet = time.monotonic() - self._own_work_at >= OWN_TURN_QUIET_S
        return quiet or waited >= OWN_TURN_END_S

    def close(self) -> None:
        """Close the session and stop reading."""
        super().close()
        if self._output is not None:
            self._output.close()

    def _watch_output(self) -> None:
        """Read what the agent does until a turn begins."""
        # Without a thread to spare, the next turn reads it.
        with contextlib.suppress(RuntimeError):
            self._read_shared().watch(True)

    def _read_shared(self) -> SharedOutput:
        if self._output is None:
            assert self._lines is not None
            self._lines = self._output = SharedOutput(
                self._lines, self._between_turns, log_ids=self._context.log_ids
            )
        return self._output

    def _between_turns(self, line: str) -> None:
        """Handle a line between turns, or give the process up: nobody would read on.

        The next turn then begins in a new one, or fails with the error if it has begun here.
        """
        try:
            self._follow_own_work(line)
        except Exception as exc:
            print(f"resident agent process given up between turns: {exc}", file=sys.stderr)
            self._given_up = True
            if self._process is not None:
                self._process.abandon()
            raise

    def process_alive(self) -> bool:
        """Whether the process still runs and takes another turn."""
        return not self._given_up and super().process_alive()

    def _follow_own_work(self, line: str) -> None:
        """Stop a turn that the agent starts by itself: nobody could see it or stop it.

        It works on the owner's plan. What it was about, such as a command that ended, stays in
        the agent's conversation, so that the next turn knows of it.
        """
        value = self._object(line)
        if value is None:
            return
        if "method" not in value and value.get("id") == self._read_mark():
            self._cancel_read_at = time.monotonic()
            return
        if "method" in value and "id" in value:
            with contextlib.suppress(DriverError):
                self._answer_request(value, refused=True)
        self._work.note(value, self.runtime.session_id)
        update = _mapping(_mapping(value.get("params")).get("update"))
        if self._left_calls and _finished(update):
            self._left_calls.discard(str(update.get("toolCallId")))
            self._own_work_at = time.monotonic()
            # Too early where the turn that the agent starts for that has not begun.
            self._cancel()
        if _mapping(value.get("params")).get("sessionId") == self.runtime.session_id:
            self._keep_for_next_turn(update, line)
        # A subagent's updates count too, which name a session of its own.
        works = value.get("method") == "session/update" and one_of(
            update.get("sessionUpdate"), _WORKS
        )
        if not works and self._work.own_prompt is None and not self._work.agents:
            return
        self._own_work_at = time.monotonic()
        if time.monotonic() - self._stopped_at >= STOP_AGAIN_S:
            self._stop_own_work()

    def _shortened(self, update: dict[str, Any]) -> dict[str, Any]:
        """An update of a call without what no row shows, and a long one with its output cut.

        Grok repeats a command's output as a list of bytes, several times as long.
        """
        output, failed = self._outcome(update)
        if "rawOutput" in update:
            block = {"type": "text", "text": output}
            file = _named_file(update)
            update = {
                **{key: value for key, value in update.items() if key != "rawOutput"},
                "status": "failed" if failed else update.get("status"),
                "content": [block],
                "locations": [file] if file else [],
            }
        if len(json.dumps(update)) <= _KEPT_UPDATE_CHARS:
            return update
        shown = {"title": str(update.get("title") or ""), "output": output}
        shown = cut_by_runner(shown, title=_TOOL_NAME_CHARS, output=_TOOL_OUTPUT_CHARS)
        file = _named_file(update)
        return {
            **{key: update.get(key) for key in ("sessionUpdate", "toolCallId", "kind")},
            "status": "failed" if failed else update.get("status"),
            "title": shown["title"],
            "content": [{"type": "text", "text": shown["output"]}],
            "locations": [file] if file else [],
        }

    def _keep_for_next_turn(self, update: dict[str, Any], line: str) -> None:
        """Keep the name the agent gave its session, and the calls it made by itself."""
        kind, call_id = update.get("sessionUpdate"), str(update.get("toolCallId") or "")
        if kind == "session_info_update" and session_title_payload(update.get("title")):
            self._named = line
        elif kind == "tool_call" and call_id and call_id not in self._own_calls:
            self._own_calls.begin(call_id, self._shortened(update))
        elif kind == "tool_call_update" and call_id in self._own_calls:
            if _finished(update):
                self._own_calls.end(call_id, self._shortened(update))
            else:
                self._own_calls.add(call_id, self._shortened(update))

    def _kept_lines(self) -> Iterator[str]:
        """What the agent did between the turns, for the turn that begins."""
        calls, self._own_calls = self._own_calls, OwnCalls()
        named, self._named = self._named, ""
        for update in calls.updates():
            params = {"sessionId": self.runtime.session_id, "update": update}
            yield json.dumps({"jsonrpc": "2.0", "method": "session/update", "params": params})
        if named:
            yield named

    def _stop_own_work(self) -> None:
        """Cancel what the agent does by itself; Grok Build ends its subagents too."""
        self._stopped_at = time.monotonic()
        self._cancel()

    def _cancel(self) -> None:
        self._cancels += 1
        self._cancel_read_at = None
        params = {"sessionId": self.runtime.session_id}
        try:
            self._send({"method": "session/cancel", "params": params})
            # Nothing answers a cancel. An agent that stood still reads it late, so the prompt
            # waits for the answer to a request after it: that there is no such method.
            self._send({"id": self._read_mark(), "method": CANCEL_READ, "params": params})
        except DriverError:
            self._cancel_read_at = time.monotonic()

    def _read_mark(self) -> str:
        return f"cancel-read-{self._cancels}"

    # -- a turn --------------------------------------------------------------

    def turn_lines(self, turn: JsonResidentTurn[AcpRuntime]) -> Iterator[str]:
        """The turn's lines, the prompt's answer last.

        Grok Build answers while subagents it started still work, and takes their results in
        turns of its own. The run goes on until then, and fails if the last of them did.
        """
        assert isinstance(turn, AcpTurn)
        yield from self._kept_lines()
        answer: str | None = None
        lines = super().turn_lines(turn)
        while answer is None or self._work.goes_on:
            line = next(lines) if answer is None else self._line_after_answer()
            if line is None:
                # No agent is at work either, or the line would be waited for.
                self._work.clear()
                break
            value = self.read_line(line) or {}
            if self._work.note(value, self.runtime.session_id):
                self._owners_prompt_runs(turn)
            turn.worked = turn.worked or self._works_on(value, turn)
            self._limit_retries(value, turn)
            if answer is None and self._cancelled_unasked(value, turn):
                if self._sent_again(turn):
                    yield line
                    continue
                if not turn.stopped:
                    reason = turn.gave_up or (_CUT_SHORT if turn.worked else _CANCELLED)
                    line = self._failed_answer(line, {"message": reason})
            if answer is None and self._answers_too_early(value, turn):
                answer, turn.answered, self._work.error = line, True, None
                continue
            yield line
        assert answer is not None
        # Given up only now, the prompt's own answer still stands.
        if self._work.error is not None and not turn.gave_up:
            answer = self._failed_answer(answer, self._work.error)
        yield answer

    @staticmethod
    def _failed_answer(answer: str, error: dict[str, Any]) -> str:
        """The prompt's answer as a failure. Its result stays, since that can hold the usage."""
        return json.dumps({**json.loads(answer), "error": error})

    def _limit_retries(self, value: dict[str, Any], turn: AcpTurn) -> None:
        """Stop the turn once the vendor has failed the session for too long.

        A subagent's requests count for nothing: the agent that waits for it can be at work
        itself, and the cancel would end that too. Nor does a request beside a running call.
        """
        params = _mapping(value.get("params"))
        if params.get("sessionId") != self.runtime.session_id:
            return
        retry = self.runtime.model_retry(value)
        if retry is None:
            update = _mapping(params.get("update"))
            if value.get("method") == "session/update" and one_of(
                update.get("sessionUpdate"), _WORKS
            ):
                turn.failing_since = None
            return
        if turn.unkinded is not None or not turn.reported_tools <= turn.finished_tools:
            return
        now = time.monotonic()
        turn.failing_since = turn.failing_since or now
        if turn.gave_up or now - turn.failing_since < FAILING_S:
            return
        turn.gave_up = retry["message"] or "the model provider keeps failing"
        with contextlib.suppress(StaleActivationWrite):  # The owner stopped it just now.
            cancelled = {"sessionId": self.runtime.session_id}
            self._send({"method": "session/cancel", "params": cancelled}, activation=turn)

    def _works_on(self, value: dict[str, Any], turn: AcpTurn) -> bool:
        """Whether a line shows that the agent has begun the turn's prompt.

        What it reports as its process starts, and the late end of an earlier call, do not. A
        call that begins does, a subagent's too, because the prompt sent again could repeat it.
        """
        params = _mapping(value.get("params"))
        update = _mapping(params.get("update"))
        if value.get("method") != "session/update":
            return False
        kind, call_id = update.get("sessionUpdate"), update.get("toolCallId")
        if kind == "tool_call":
            return True
        if params.get("sessionId") != self.runtime.session_id:
            return False
        if kind == "tool_call_update":
            return not (isinstance(call_id, str) and call_id in turn.earlier_calls)
        prompt = self._work.prompt_of(value)
        return one_of(kind, _WORKS) and not (prompt is not None and self._work.is_own(prompt))

    def _cancelled_unasked(self, value: dict[str, Any], turn: AcpTurn) -> bool:
        """Whether the agent answers the prompt as cancelled though nobody stopped the turn.

        An agent that stood still for a while can read the cancel for its own turn together
        with the prompt after it, and take it for that one. Antigravity does (1.5.25).
        """
        cancelled = _mapping(value.get("result")).get("stopReason") == "cancelled"
        return cancelled and self._answers_prompt(value, turn) and not turn.stopped

    def _sent_again(self, turn: AcpTurn) -> bool:
        """Send the prompt once more, unless the agent has begun it or a Stop came meanwhile."""
        if turn.worked or turn.sent_again or turn.gave_up:
            return False
        turn.sent_again, answered = True, turn.protocol_turn_id
        try:
            # A Stop marks the turn before its cancel is written, so the prompt never follows it.
            self._send_prompt(turn, admission=lambda: not turn.stopped)
        except (QuestionWriteRefused, StaleActivationWrite):
            turn.protocol_turn_id = answered
            return False
        return True

    def _line_after_answer(self) -> str | None:
        """The next line of work that goes on after the answer; ``None`` if none is to come."""
        working = self._work.agents or self._work.own_prompt is not None
        try:
            line = self._read_shared().get(None if working else TAKES_RESULT_S)
        except queue.Empty:
            return None
        # The end of the process is the turn's failure.
        return self._next_line() if line is None else line

    def _answers_too_early(self, value: dict[str, Any], turn: AcpTurn) -> bool:
        return (
            self._work.goes_on
            and not turn.stopped
            and not turn.gave_up
            and self._answers_prompt(value, turn)
            and value.get("error") is None
            and self._prompt_failure(value) is None
        )

    def _owners_prompt_runs(self, turn: AcpTurn) -> None:
        """A Stop sent before the prompt ran ended the agent's own turn, and not the prompt."""
        if turn.stopped and not turn.begun:
            self.interrupt_turn(turn)
        turn.begun = True

    def _is_elsewhere(self, value: dict[str, Any], update: dict[str, Any], turn: AcpTurn) -> bool:
        """Whether an update belongs to an earlier turn or to one of the agent's own.

        The calls of its own turn ahead of the prompt are shown: they may change the workspace.
        """
        prompt, call_id = self._work.prompt_of(value), update.get("toolCallId")
        call_id = call_id if isinstance(call_id, str) else ""
        if update.get("sessionUpdate") == "tool_call":
            turn.earlier_calls.discard(call_id)
        elif call_id in turn.earlier_calls:
            turn.told_of_earlier = turn.told_of_earlier or _finished(update)
            return True
        if prompt is not None and self._work.is_own(prompt) and not turn.answered:
            return not one_of(update.get("sessionUpdate"), _CALLS)
        if prompt is not None and prompt != turn.shown_prompt:
            turn.shown_prompt, turn.new_prompt = prompt, True
        return False

    def _start_protocol_turn(
        self, turn_input: TurnInput, turn: JsonResidentTurn[AcpRuntime]
    ) -> None:
        assert isinstance(turn, AcpTurn)
        prompt = [{"type": "text", "text": turn_input.prompt}]
        if self._instructions_due:
            # Their own block, before the owner's words.
            prompt.insert(0, {"type": "text", "text": self._instructions_due})
            self._instructions_due = ""
        turn.prompt = prompt
        self._send_prompt(turn, activate=True)

    def _send_prompt(self, turn: AcpTurn, **fence: Any) -> None:
        turn.protocol_turn_id = request_id = self._request_id("prompt")
        self._send(
            {
                "id": request_id,
                "method": "session/prompt",
                "params": {"sessionId": self.runtime.session_id, "prompt": turn.prompt},
            },
            activation=turn,
            **fence,
        )

    @staticmethod
    def _answers_prompt(value: dict[str, Any], turn: JsonResidentTurn[AcpRuntime]) -> bool:
        return (
            "method" not in value
            and value.get("id") == turn.protocol_turn_id
            and ("result" in value or "error" in value)
        )

    def line_settles_turn(
        self, line: str, turn: JsonResidentTurn[AcpRuntime]
    ) -> tuple[bool, bool, bool]:
        """The prompt's answer ends the turn: with why it stopped, or with an error.

        The agent keeps its session after either, unless the error says the session is gone.
        """
        value = self.read_line(line)
        if value is None:
            return False, False, False
        require(value, "method", str)
        if "method" in value:
            require(value, "id", str, int)  # A request: the agent waits for its answer.
        elif value.get("error") is not None:
            # JSON-RPC 2.0: null where the agent cannot tell what it answers.
            require(value, "id", *OPTIONAL_TEXT)
        elif "result" in value or "error" in value:
            require(value, "id", str)  # An answer, and every id sent is text.
        if not self._answers_prompt(value, turn):
            return False, False, False
        error = value.get("error")
        if error is not None:
            if self.runtime.session_elsewhere(_mapping(error)):
                self.retire_after_turn = True
            return True, True, not self.runtime.session_lost(_mapping(error))
        return True, self._prompt_failure(value) is not None, True

    def unreadable_answer(
        self, value: dict[str, Any], turn: JsonResidentTurn[AcpRuntime]
    ) -> str | None:
        """An update that may be a piece of the answer."""
        if value.get("method") != "session/update" or "id" in value:
            return None
        params = value.get("params")
        if not isinstance(params, dict):
            return unreadable(value, "params", dict)
        update = params.get("update")
        if not isinstance(update, dict):
            return unreadable(params, "update", dict)
        problem = unreadable(update, "sessionUpdate", str)
        if problem is not None or update.get("sessionUpdate") != "agent_message_chunk":
            return problem
        return (
            unreadable(params, "sessionId", str)
            or unreadable(update, "messageId", *OPTIONAL_TEXT)
            or _unreadable_content(update)
        )

    #: The updates that only report on the turn; a thought chunk ends the answer's block.
    _REPORTS = frozenset({"tool_call", "tool_call_update", "plan", "session_info_update"})

    def line_only_reports(self, value: dict[str, Any]) -> bool:
        """An update of a tool call, the plan or the session's name."""
        update = _mapping(value.get("params")).get("update")
        return (
            "id" not in value
            and value.get("method") == "session/update"
            and isinstance(update, dict)
            and one_of(update.get("sessionUpdate"), self._REPORTS)
        )

    def events_for_protocol_line(
        self, line: str, turn: JsonResidentTurn[AcpRuntime]
    ) -> list[HarnessEvent]:
        """Every event one line of ``turn`` stands for; a block is reported when it ends."""
        assert isinstance(turn, AcpTurn)
        value = self.read_line(line)
        if value is None:
            return [HarnessEvent(LINE, raw_line=line)]
        if self._answers_prompt(value, turn):
            failure = self._prompt_failure(value)
            if failure is not None:
                self._notice = ""
            events = [*self._end_block(turn, line), *self.held_use(turn, line)]
            turn.preview.clear()
            events += self._usage(value, line)
            if failure is not None:
                events.append(HarnessEvent(ERROR, failure, raw_line=line))
            return events or [HarnessEvent(LINE, raw_line=line)]
        if "method" in value and "id" in value:
            self._answer_request(value, turn)
            return [HarnessEvent(LINE, raw_line=line)]
        params = _mapping(value.get("params"))
        update = params.get("update")
        if (
            value.get("method") != "session/update"
            or not isinstance(update, dict)
            or params.get("sessionId") != self.runtime.session_id
            or self._is_elsewhere(value, update, turn)
        ):
            retry = self.runtime.model_retry(value)
            if retry is not None:
                retry = cut_by_runner(retry, message=_ERROR_MESSAGE_CHARS)
                return [_event(LIFECYCLE, retry, line)]
            return self._usage(value, line) or [HarnessEvent(LINE, raw_line=line)]
        return [
            *self.held_use(turn, line, update),
            *self._update_events(update, turn, line),
        ]

    def _usage(self, value: dict[str, Any], line: str) -> list[HarnessEvent]:
        """What a prompt spent in all its model calls, where the agent says so."""
        usage = self.runtime.prompt_usage(value)
        if usage is None:
            return []
        return [HarnessEvent(USAGE, {"usage": usage, "usage_scope": "attempt"}, raw_line=line)]

    def _update_events(
        self, update: dict[str, Any], turn: AcpTurn, line: str
    ) -> list[HarnessEvent]:
        """The events of one update of the session's."""
        kind = update.get("sessionUpdate")
        if kind == "agent_message_chunk":
            return self._message_chunk(update, turn, line)
        if kind == "agent_thought_chunk":
            events = [] if turn.block_kind == THINKING else self._end_block(turn, line)
            turn.block_kind = THINKING
            self._gather(turn, _content_text(update.get("content")), limit=_GATHERED_THINKING_CHARS)
            return events or [HarnessEvent(LINE, raw_line=line)]
        if kind == "tool_call":
            if update.get("toolCallId") and not update.get("kind") and not _finished(update):
                turn.unkinded = update
                return self._end_block(turn, line) or [HarnessEvent(LINE, raw_line=line)]
            tool_events = self._tool_events(update, turn, line)
            return [*self._end_block(turn, line), *tool_events]
        if kind == "tool_call_update":
            call_id = str(update.get("toolCallId") or "")
            if not _finished(update) or call_id in turn.finished_tools:
                self._note_file(call_id, update, turn)
                return [HarnessEvent(LINE, raw_line=line)]
            tool_events = self._tool_events(update, turn, line)
            return [*self._end_block(turn, line), *tool_events]
        return self._other_update(kind, update, turn, line)

    def _other_update(
        self, kind: object, update: dict[str, Any], turn: AcpTurn, line: str
    ) -> list[HarnessEvent]:
        """A plan, the name the agent gave its session, or an update nothing shows."""
        if kind == "plan":
            text = _plan_text(update.get("entries"))
            if text:
                plan = _text_event(THINKING, text, line)
                return [*self._end_block(turn, line), plan]
        elif kind == "session_info_update" and self.runtime.names_sessions:
            # The control plane may name the conversation after it.
            payload = session_title_payload(update.get("title"))
            if payload is not None:
                return [HarnessEvent(LIFECYCLE, payload, raw_line=line)]
        # Commands, modes and usage: nothing the conversation shows.
        return [HarnessEvent(LINE, raw_line=line)]

    def _message_chunk(
        self, update: dict[str, Any], turn: AcpTurn, line: str
    ) -> list[HarnessEvent]:
        """Gather a piece of the answer, and preview it when a preview is due."""
        message_id = update.get("messageId")
        if not isinstance(message_id, str):
            message_id = ""
        events: list[HarnessEvent] = []
        another = turn.new_prompt or bool(message_id and message_id != turn.block_id)
        if turn.block_kind != MESSAGE or another:
            events = self._end_block(turn, line)
            turn.new_prompt = False
            turn.block_kind = MESSAGE
            turn.block_id = message_id or f"acp-{secrets.token_hex(8)}"
        text, held = _content_text(update.get("content")), self._notice
        self._notice = text if self.runtime.failure_notice(text) is not None else ""
        text = held if self._notice else held + text
        self._gather(turn, text)
        assert turn.block_id is not None
        piece = turn.preview.add(turn.block_id, text)
        if piece:
            events.append(HarnessEvent(RAW, piece, raw_line=line))
        return events or [HarnessEvent(LINE, raw_line=line)]

    @staticmethod
    def _gather(turn: AcpTurn, text: str, *, limit: int | None = None) -> None:
        if limit is not None:
            text = text[: max(0, limit - turn.block_chars)]
        if text:
            turn.block_held.hold(text)
            turn.block_text.append(text)
            turn.block_chars += len(text)

    def _end_block(self, turn: AcpTurn, line: str) -> list[HarnessEvent]:
        """The block being gathered, whole, now that something else has begun."""
        kind, text = turn.block_kind, "".join(turn.block_text) + self._notice
        self._notice = ""
        preview_id = turn.block_id if kind == MESSAGE else None
        events: list[HarnessEvent] = []
        if kind is not None and text.strip():
            events = [_text_event(kind, text, line, preview_id)]
        if preview_id:
            turn.preview.finish(preview_id)
        # Taken only once its event is made, so nothing before this loses it.
        turn.block_held.clear()
        turn.block_kind, turn.block_id, turn.block_text, turn.block_chars = None, None, [], 0
        return events

    def held_use(
        self, turn: AcpTurn, line: str, update: dict[str, Any] | None = None
    ) -> list[HarnessEvent]:
        """The use of a call that came without its kind, at the line after it.

        Grok Build sends the kind, a title for people and the file in an update of their own,
        right after the call (1.0.92). An update names only what it changes.
        """
        call, turn.unkinded = turn.unkinded, None
        if call is None:
            return []
        if update is not None and update.get("toolCallId") == call["toolCallId"]:
            named = ("title", "kind", "locations", "content")
            call = {**call, **{key: update[key] for key in named if update.get(key)}}
        return self._tool_events({**call, "status": None}, turn, line)

    @staticmethod
    def _note_file(call_id: str, update: dict[str, Any], turn: AcpTurn) -> None:
        """Keep the file that an update names for a call, for the call's result."""
        path = _named_file(update).get("path")
        if path is None or not call_id or call_id in turn.finished_tools:
            return
        turn.ids_held.change(added=path, dropped=turn.tool_files.get(call_id, ""))
        turn.tool_files[call_id] = path

    def _tool_events(self, update: dict[str, Any], turn: AcpTurn, line: str) -> list[HarnessEvent]:
        """A tool call's use the first time it is seen, and its result once it has one."""
        call_id = str(update.get("toolCallId") or "")
        events: list[HarnessEvent] = []
        if not call_id or call_id not in turn.reported_tools:
            use = _tool_use(update, line)
            if call_id:
                turn.note_reported(call_id)
                turn.ids_held.hold(use.payload["name"])
                turn.tool_names[call_id] = use.payload["name"]
            events.append(use)
        if _finished(update):
            if call_id:
                turn.ids_held.hold_new(call_id, turn.finished_tools)
                turn.finished_tools.add(call_id)
            name = turn.tool_names.get(call_id) or str(update.get("title") or "tool")
            events.append(self._tool_result(update, name, turn.tool_files.get(call_id), line))
        return events

    def _signed_out(self) -> SubscriptionSignInRequired:
        """The refusal of an agent that says it holds no login."""
        kept = self._context.keeps_sign_in
        return SubscriptionSignInRequired(self.runtime.vendor, kept=kept)

    def _outcome(self, update: dict[str, Any]) -> tuple[str, bool]:
        """What a finished call printed, and whether it failed."""
        raw = update.get("rawOutput")
        code, content = exit_code(raw), _content_text(update.get("content"))
        if code or not content:
            own = self.runtime.tool_output(raw)
            content = own if own is not None else content or _payload_text(raw)
        return content, update.get("status") == "failed" or code != 0

    def _tool_result(
        self, update: dict[str, Any], name: str, path: str | None, line: str
    ) -> HarnessEvent:
        """A finished ``tool_call`` or ``tool_call_update`` as its result."""
        content, failed = self._outcome(update)
        payload = {
            "tool_use_id": update.get("toolCallId"),
            "name": name,
            "is_error": failed,
            "content": content,
            **({"path": path} if path else {}),
            **_named_file(update),
        }
        payload = cut_by_runner(payload, name=_TOOL_NAME_CHARS, content=_TOOL_OUTPUT_CHARS)
        return _event(TOOL_RESULT, payload, line)

    def _prompt_failure(self, value: dict[str, Any]) -> dict[str, Any] | None:
        """The error the owner reads when the prompt failed or stopped short, else ``None``."""
        error = self.runtime.read_error(value.get("error"))
        if error is None and self._notice:
            error = self.runtime.failure_notice(self._notice)
        if error is not None:
            if _mapping(error).get("code") == AUTH_REQUIRED_CODE:
                return {"text": str(self._signed_out())}
            lead = f"{self.runtime.agent} could not run the turn: "
            return cut_by_runner(
                {"text": lead + _error_text(error)}, text=len(lead) + _ERROR_MESSAGE_CHARS
            )
        result = value.get("result")
        problem = (
            unreadable(result, "stopReason", *OPTIONAL_TEXT)
            if isinstance(result, dict)
            else unreadable(value, "result", *OPTIONAL_OBJECT)
        )
        if problem is not None:
            return {"text": unreadable_text(problem)}
        reason = _mapping(result).get("stopReason")
        stopped = _STOPPED.get(str(reason))
        return {"text": stopped.format(agent=self.runtime.agent)} if stopped else None

    def interrupt_turn(self, turn: JsonResidentTurn[AcpRuntime]) -> None:
        """Cancel the running prompt; the agent answers it with ``cancelled``."""
        self._send(
            {"method": "session/cancel", "params": {"sessionId": self.runtime.session_id}},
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
        """ACP has no fork: a chat on an agent over ACP cannot be forked."""
        del source_session_id, operation_id, source_native_turn_no
        raise DriverError(f"{self.runtime.agent} chats cannot be forked")


def _content_text(content: Any) -> str:
    """The text of an ACP content block, or of a list of them; nothing else is text.

    An agent chooses how deep its lists nest, so the walk recurses into none.
    """
    texts: list[str] = []
    pending = [content]
    while pending:
        block = pending.pop()
        if isinstance(block, list):
            pending.extend(reversed(block))
        elif not isinstance(block, dict):
            continue
        elif block.get("type") == "text":
            texts.append(str(block.get("text") or ""))
        # A tool call's content wraps its block: {"type": "content", "content": {...}}.
        elif block.get("type") == "content":
            pending.append(block.get("content"))
        elif block.get("type") == "diff":
            texts.append(f"{block.get('path') or ''} changed")
    return "".join(texts)


def _unreadable_content(update: dict[str, Any]) -> str | None:
    """What keeps the text of a chunk's content, a block or a list of them, from being read."""
    problem = unreadable(update, "content", dict, list)
    pending = [update.get("content")]
    while problem is None and pending:
        block = pending.pop()
        if isinstance(block, list):
            pending.extend(block)
        elif isinstance(block, dict):
            problem = unreadable(block, "type", str)
            if problem is None and block.get("type") == "text":
                problem = unreadable(block, "text", str)
            elif problem is None and block.get("type") == "content":
                problem = unreadable(block, "content", dict, list)
                pending.append(block.get("content"))
        elif block is not None or "content" in update:
            problem = "a block of its content is not an object"
    return problem


def _finished(update: dict[str, Any]) -> bool:
    """Whether a tool call update carries the call's final state."""
    return one_of(update.get("status"), {"completed", "failed"})


def _named_file(update: dict[str, Any]) -> dict[str, str]:
    """The first file a tool call names, where it works or in a diff it made, as ``path``.

    Its ``rawInput`` names it too, but under a key of the agent's own.
    """
    for entry in (*_list(update.get("locations")), *_list(update.get("content"))):
        path = entry.get("path") if isinstance(entry, dict) else None
        if isinstance(path, str) and 0 < len(path) <= _PATH_CHARS:
            return {"path": path}
    return {}


def _tool_use(update: dict[str, Any], line: str) -> HarnessEvent:
    """A ``tool_call`` update as the tool use the UI renders."""
    title = str(update.get("title") or update.get("kind") or "tool")
    raw_input = update.get("rawInput")
    payload = {
        "name": title,
        "id": update.get("toolCallId"),
        "input": raw_input if raw_input is not None else {"title": title},
        **({"kind": update.get("kind")} if update.get("kind") else {}),
        **_named_file(update),
    }
    return _event(TOOL_USE, cut_by_runner(payload, name=_TOOL_NAME_CHARS), line)


def _text_event(kind: str, text: str, line: str, preview_id: str | None = None) -> HarnessEvent:
    """One whole answer (``message``) or reasoning (``thinking``) block."""
    if kind == THINKING:
        return _event(THINKING, cut_by_runner({"text": text}, text=_THINKING_CHARS), line)
    return _event(MESSAGE, {"text": text, "preview_id": preview_id}, line)


def _event(kind: str, payload: dict[str, Any], line: str) -> HarnessEvent:
    """An event whose payload is bounded before its other events and the runner see it."""
    return HarnessEvent(kind, bound_event_payload(payload), raw_line=line)


def _error_text(error: object) -> str:
    """A JSON-RPC error's message, whole; never its data, which may hold anything."""
    return str(_mapping(error).get("message") or "unknown error")


#: Antigravity's names for a level the platform names otherwise, in lower case letters
#: (Extra sets "Extra High").
_LEVEL_NAMES = {"xhigh": ("xhigh", "extra", "extrahigh")}


def _config_option(options: list[Any], category: str) -> dict[str, Any] | None:
    """The session's option of ``category`` (ACP's ``model``, ``thought_level``), if it has one."""
    return next(
        (
            option
            for option in options
            if isinstance(option, dict)
            and option.get("category") == category
            and isinstance(option.get("id"), str)
        ),
        None,
    )


def _offered_models(result: dict[str, Any]) -> list[object]:
    """The model ids a session offers, from the places :meth:`AcpSession._select_model` sets one."""
    option = _config_option(_list(result.get("configOptions")), "model")
    if option is not None:
        return [choice["value"] for choice in _choices(option)]
    available = _list(_mapping(result.get("models")).get("availableModels"))
    return [entry.get("modelId") for entry in available if isinstance(entry, dict)]


def _choices(option: dict[str, Any]) -> list[dict[str, Any]]:
    """A select option's choices, those in its groups included."""
    found: list[Any] = []
    for entry in _list(option.get("options")):
        grouped = entry.get("options") if isinstance(entry, dict) else None
        found.extend(grouped if isinstance(grouped, list) else [entry])
    return [
        choice
        for choice in found
        if isinstance(choice, dict) and isinstance(choice.get("value"), str)
    ]


def _choice_label(choice: dict[str, Any]) -> str:
    """A choice as the session names it, bounded."""
    return str(choice.get("name") or choice["value"])[:40]


def _letters(text: object) -> str:
    return "".join(character for character in str(text or "").lower() if character.isalpha())


def _level_choice(option: dict[str, Any], effort: str) -> str | None:
    """The value of the option's choice for ``effort``: by its value, else by its name."""
    names = _LEVEL_NAMES.get(effort, (effort,))
    choices = _choices(option)
    for key in ("value", "name"):
        for choice in choices:
            if _letters(choice.get(key)) in names:
                return str(choice["value"])
    return None


def _plan_text(entries: object) -> str:
    """An ACP plan as a checklist, or ``""`` for none."""
    marks = {"completed": "x", "in_progress": "~"}
    lines = [
        f"- [{marks.get(str(entry.get('status')), ' ')}] {entry.get('content')}"
        for entry in _list(entries)
        if isinstance(entry, dict) and entry.get("content")
    ]
    return "Plan:\n" + "\n".join(lines) if lines else ""
