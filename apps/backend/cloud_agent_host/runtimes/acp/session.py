"""An agent's live session over its Agent Client Protocol (ACP) mode: one resident process.

ACP v1 is JSON-RPC 2.0, one message per line. The process starts with
``initialize``; a chat's first process opens its session with ``session/new``
and a later one picks it up with ``session/resume`` (or ``session/load``, whose
replayed history is dropped: the platform keeps its own). Each turn is one
``session/prompt``, whose answer -- with the reason the turn stopped -- arrives
after every ``session/update`` of the turn. ``session/cancel`` interrupts it.

The client offers the agent nothing of its own (no file system, no terminal):
the agent reads, writes and runs commands itself, inside the sandbox. A
request for anything else is refused; a permission request is allowed once,
as every agent here runs its tools without asking.

The protocol has no message ids an update must carry: the answer is whatever
``agent_message_chunk`` text arrives until the agent does something else, and
reasoning likewise. The turn gathers each block and reports it whole when it
ends, previewing the answer as it is written.

The platform's instructions go where the agent reads them: in ``session/new``'s
``_meta`` for one that reads it there (``AcpRuntime.session_meta``), and in
``session/resume``'s too for one that keeps them only for its process
(``AcpRuntime.meta_on_resume``); otherwise ahead of the first prompt of a new
session, which a later process resuming that session finds in its history.
"""

from __future__ import annotations

import secrets
from typing import TYPE_CHECKING, Any

from cloud_agent_host.drivers import (
    DriverError,
    JsonResidentSession,
    JsonResidentTurn,
    TurnInput,
)
from cloud_agent_host.harness_event import LINE, HarnessEvent
from cloud_agent_host.runtimes import (
    ERROR,
    LIFECYCLE,
    MESSAGE,
    RAW,
    THINKING,
    cut_by_runner,
    one_of,
    sent_whole_chars,
)
from cloud_agent_host.runtimes.acp.adapter import (
    AUTH_REQUIRED_CODE,
    THINKING_CHARS,
    AcpRuntime,
    unreadable_content,
)
from cloud_agent_host.runtimes.unreadable import (
    OPTIONAL_OBJECT,
    OPTIONAL_TEXT,
    require,
    unreadable,
    unreadable_text,
)
from cloud_agent_host.subscription_sign_in import SubscriptionSignInRequired
from cloud_agent_shared.event_payloads import session_title_payload

if TYPE_CHECKING:
    from cloud_agent_host.container.sandbox import SandboxProcess
    from cloud_agent_host.runtimes.events import NormalizedEvent

#: The ACP version this client speaks.
PROTOCOL_VERSION = 1
#: What the client offers the agent: nothing. Advertised as such, so a
#: conforming agent never asks; one that asks anyway is refused.
CLIENT_CAPABILITIES: dict[str, Any] = {
    "fs": {"readTextFile": False, "writeTextFile": False},
    "terminal": False,
}
METHOD_NOT_FOUND = -32601
#: How much reasoning a block gathers: one character past what reaches the
#: runner whole, which keeps :data:`THINKING_CHARS` of it once masked, so a
#: longer block reaches it cut with the truncation notice.
_GATHERED_THINKING_CHARS = sent_whole_chars(THINKING_CHARS) + 1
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


class AcpTurn(JsonResidentTurn[AcpRuntime]):
    """One prompt turn, and the answer or reasoning block it is gathering."""

    def __init__(self, session: AcpSession, process: SandboxProcess) -> None:
        """Start with no block, and no tool call seen."""
        super().__init__(session, process)
        #: MESSAGE or THINKING while a block is being written, else ``None``.
        self.block_kind: str | None = None
        #: The block's preview id (an answer's) or ``None``.
        self.block_id: str | None = None
        self.block_text: list[str] = []
        self.block_chars = 0
        #: Each tool call's title, for its result; and the calls with results.
        self.tool_names: dict[str, str] = {}
        self.finished_tools: set[str] = set()


class AcpSession(JsonResidentSession[AcpRuntime]):
    """An agent's ACP mode with an explicit native session id.

    Verified against Grok Build 1.0.92, Muse Code 1.4.25 and Antigravity
    1.5.25: ``initialize``, and ``session/new`` answering error ``-32000`` with
    no sign-in.
    """

    #: The platform's instructions, until the first prompt of a new session
    #: carries them (an agent that reads none from ``session/new``).
    _instructions_due = ""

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
            provides_isolation=self._context.provides_isolation,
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

    def _send(self, message: dict[str, Any]) -> None:
        self._write_json({"jsonrpc": "2.0", **message})

    def _call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """Send a request outside a turn and return its answer.

        Notifications that arrive first are setup state or, after
        ``session/load``, the replayed history: dropped. A request the agent
        makes meanwhile is answered as during a turn.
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
                return value

    def _raise_for_error(self, method: str, answer: dict[str, Any]) -> dict[str, Any]:
        """The answer's result, or the failure its error stands for."""
        error = answer.get("error")
        if error is None:
            result = answer.get("result")
            return result if isinstance(result, dict) else {}
        if isinstance(error, dict) and error.get("code") == AUTH_REQUIRED_CODE:
            raise SubscriptionSignInRequired(self.runtime.vendor)
        raise DriverError(f"{self.runtime.agent} refused {method}: {_error_message(error)}")

    def _initialize_protocol(self) -> None:
        initialized = self._raise_for_error(
            "initialize",
            self._call(
                "initialize",
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "clientCapabilities": CLIENT_CAPABILITIES,
                    "clientInfo": {"name": "cloud-agent", "title": "Cloud Agent", "version": "1"},
                },
            ),
        )
        if initialized.get("protocolVersion") != PROTOCOL_VERSION:
            raise DriverError(f"{self.runtime.agent} does not speak ACP version 1")
        capabilities = initialized.get("agentCapabilities")
        capabilities = capabilities if isinstance(capabilities, dict) else {}
        params: dict[str, Any] = {"cwd": self._context.workdir, "mcpServers": []}
        # Part of the session from when it is created, and kept by every later
        # process that resumes it: in its system prompt where the agent reads
        # them from ``_meta`` (given again on resuming to one that keeps them
        # only for its process), else in its first prompt.
        instructions = self._context.platform_instructions
        meta = self.runtime.session_meta(instructions) if instructions else None
        if self._resume_session_id:
            if meta is not None and self.runtime.meta_on_resume:
                params["_meta"] = meta
            session_capabilities = capabilities.get("sessionCapabilities")
            if isinstance(session_capabilities, dict) and "resume" in session_capabilities:
                method = "session/resume"
            elif capabilities.get("loadSession") is True:
                method = "session/load"
            else:
                raise DriverError(f"{self.runtime.agent} cannot resume its session")
            result = self._raise_for_error(
                method, self._call(method, {**params, "sessionId": self._resume_session_id})
            )
            session_id: object = self._resume_session_id
        else:
            if meta is not None:
                params["_meta"] = meta
            result = self._raise_for_error("session/new", self._call("session/new", params))
            session_id = result.get("sessionId")
            if instructions and meta is None:
                self._instructions_due = instructions
        if not isinstance(session_id, str) or not session_id:
            raise DriverError(f"{self.runtime.agent} opened no session")
        self.runtime.session_id = session_id
        self.list_models(_offered_models(result))
        self._select_thought_level(self._select_model(result))

    def _select_model(self, result: dict[str, Any]) -> list[Any]:
        """Run the turn's model, which a resumed session may not have kept.

        Only when the session says it runs another one: in its model option
        (``configOptions``), or else, for an agent whose argv cannot name the
        model (``AcpRuntime.model_in_argv``), in the models it lists
        (``models``, set with ``session/set_model``). A session that lists
        neither has nothing to change. Returns the session's options as they
        stand afterwards: another model may offer other levels.
        """
        options = result.get("configOptions")
        options = options if isinstance(options, list) else []
        if not self._model:
            return options
        option = _config_option(options, "model")
        if option is not None:
            if option.get("currentValue") != self._model:
                changed = self._set_model(
                    "session/set_config_option",
                    {"configId": option["id"], "value": self._model},
                ).get("configOptions")
                if isinstance(changed, list):
                    options = changed
            return options
        if self.runtime.model_in_argv:
            return options
        models = result.get("models")
        current = models.get("currentModelId") if isinstance(models, dict) else None
        if isinstance(current, str) and current != self._model:
            self._set_model("session/set_model", {"modelId": self._model})
        return options

    def _set_model(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        return self._raise_for_error(
            "the model", self._call(method, {"sessionId": self.runtime.session_id, **params})
        )

    def _select_thought_level(self, options: list[Any]) -> None:
        """Run the turn at its reasoning level, in the session's own thinking-level option.

        Only a turn that names a level sets one (an agent that takes none is
        refused one before it starts); at Auto the session runs at whatever
        level it has. The option's choices are matched by value as the
        platform names the level, else by name as Antigravity names its levels
        (Low, Medium, High, Extra, Max). A session with no such option, or no
        such level, fails the turn rather than run at another.
        """
        effort = self._reasoning_effort
        if not effort:
            return
        option = _config_option(options, "thought_level")
        if option is None:
            raise DriverError(f"{self.runtime.agent} offers no thinking level for {self._model}")
        value = _level_choice(option, effort)
        if value is None:
            offered = ", ".join(_choice_label(choice) for choice in _choices(option)) or "none"
            raise DriverError(
                f"{self.runtime.agent} offers no {effort} thinking level for {self._model} "
                f"(it offers {offered})"
            )
        if option.get("currentValue") != value:
            self._raise_for_error(
                "the thinking level",
                self._call(
                    "session/set_config_option",
                    {
                        "sessionId": self.runtime.session_id,
                        "configId": option["id"],
                        "value": value,
                    },
                ),
            )

    def _answer_request(self, value: dict[str, Any]) -> None:
        """Answer one request of the agent's: allow a permission once, refuse the rest."""
        method = value.get("method")
        if method == "session/request_permission":
            params = value.get("params")
            options = params.get("options") if isinstance(params, dict) else None
            choices = {
                option.get("kind"): option.get("optionId")
                for option in (options if isinstance(options, list) else [])
                if isinstance(option, dict)
                and isinstance(option.get("kind"), str)
                and isinstance(option.get("optionId"), str)
            }
            chosen = next((choices[kind] for kind in _ALLOW_KINDS if kind in choices), None)
            outcome = (
                {"outcome": "selected", "optionId": chosen} if chosen else {"outcome": "cancelled"}
            )
            self._send({"id": value.get("id"), "result": {"outcome": outcome}})
            return
        self._send(
            {
                "id": value.get("id"),
                "error": {
                    "code": METHOD_NOT_FOUND,
                    "message": f"{method} is not offered by this client",
                },
            }
        )

    # -- a turn --------------------------------------------------------------

    def _start_protocol_turn(
        self, turn_input: TurnInput, turn: JsonResidentTurn[AcpRuntime]
    ) -> None:
        request_id = self._request_id("prompt")
        turn.protocol_turn_id = request_id
        prompt = [{"type": "text", "text": turn_input.prompt}]
        if self._instructions_due:
            # Their own block, before the owner's words: the first prompt of a
            # new session, which every later process of it resumes with.
            prompt.insert(0, {"type": "text", "text": self._instructions_due})
            self._instructions_due = ""
        self._send(
            {
                "id": request_id,
                "method": "session/prompt",
                "params": {"sessionId": self.runtime.session_id, "prompt": prompt},
            }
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
        """The prompt's answer ends the turn: an error before it ran, or why it stopped."""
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
        if value.get("error") is not None:
            return True, True, False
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
            or unreadable_content(update)
        )

    #: The updates that only report on the turn. A message chunk is the answer,
    #: and a thought chunk ends the block the answer is gathered in.
    _REPORTS = frozenset({"tool_call", "tool_call_update", "plan", "session_info_update"})

    def line_only_reports(self, value: dict[str, Any]) -> bool:
        """An update of a tool call, the plan or the session's name.

        Each is read whole before :meth:`_end_block` takes the answer gathered
        so far, so one that cannot be read leaves that answer in place.
        """
        params = value.get("params")
        update = params.get("update") if isinstance(params, dict) else None
        return (
            "id" not in value
            and value.get("method") == "session/update"
            and isinstance(update, dict)
            and one_of(update.get("sessionUpdate"), self._REPORTS)
        )

    def event_for_protocol_line(
        self, line: str, turn: JsonResidentTurn[AcpRuntime]
    ) -> HarnessEvent:
        """The first event one line stands for."""
        return self.events_for_protocol_line(line, turn)[0]

    def events_for_protocol_line(
        self, line: str, turn: JsonResidentTurn[AcpRuntime]
    ) -> list[HarnessEvent]:
        """Every event one line of ``turn`` stands for; a block is reported when it ends."""
        assert isinstance(turn, AcpTurn)
        value = self.read_line(line)
        if value is None:
            return [HarnessEvent(LINE, raw_line=line)]
        if self._answers_prompt(value, turn):
            events = self._end_block(turn, line)
            turn.preview.clear()
            failure = self._prompt_failure(value)
            if failure is not None:
                events.append(HarnessEvent(ERROR, failure, raw_line=line))
            return events or [HarnessEvent(LINE, raw_line=line)]
        if "method" in value and "id" in value:
            self._answer_request(value)
            return [HarnessEvent(LINE, raw_line=line)]
        raw_params = value.get("params")
        params: dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}
        update = params.get("update")
        if (
            value.get("method") != "session/update"
            or not isinstance(update, dict)
            or params.get("sessionId") != self.runtime.session_id
        ):
            return [HarnessEvent(LINE, raw_line=line)]
        kind = update.get("sessionUpdate")
        if kind == "agent_message_chunk":
            return self._message_chunk(update, turn, line)
        if kind == "agent_thought_chunk":
            events = [] if turn.block_kind == THINKING else self._end_block(turn, line)
            turn.block_kind = THINKING
            self._gather(turn, self.runtime.chunk_text(update), limit=_GATHERED_THINKING_CHARS)
            return events or [HarnessEvent(LINE, raw_line=line)]
        if kind == "tool_call":
            tool_events = self._tool_events(update, turn, line)
            return [*self._end_block(turn, line), *tool_events]
        if kind == "tool_call_update":
            call_id = str(update.get("toolCallId") or "")
            if not self.runtime.finished(update) or call_id in turn.finished_tools:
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
                plan = _from(self.runtime.text_event(THINKING, text), line)
                return [*self._end_block(turn, line), plan]
        elif kind == "session_info_update":
            # The control plane may name the conversation after it. Grok Build
            # names its sessions itself.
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
        events: list[HarnessEvent] = []
        if turn.block_kind != MESSAGE or (
            isinstance(message_id, str) and message_id and message_id != turn.block_id
        ):
            events = self._end_block(turn, line)
            turn.block_kind = MESSAGE
            turn.block_id = (
                message_id
                if isinstance(message_id, str) and message_id
                else f"acp-{secrets.token_hex(8)}"
            )
        text = self.runtime.chunk_text(update)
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
            turn.block_text.append(text)
            turn.block_chars += len(text)

    def _end_block(self, turn: AcpTurn, line: str) -> list[HarnessEvent]:
        """The block being gathered, whole, now that something else has begun."""
        kind, text = turn.block_kind, "".join(turn.block_text)
        preview_id = turn.block_id if kind == MESSAGE else None
        events: list[HarnessEvent] = []
        if kind is not None and text.strip():
            events = [_from(self.runtime.text_event(kind, text, preview_id), line)]
        if preview_id:
            turn.preview.finish(preview_id)
        # Taken only now that its event is made: nothing before this may lose it.
        turn.block_kind, turn.block_id, turn.block_text, turn.block_chars = None, None, [], 0
        return events

    def _tool_events(self, update: dict[str, Any], turn: AcpTurn, line: str) -> list[HarnessEvent]:
        """A tool call's use the first time it is seen, and its result once it has one."""
        call_id = str(update.get("toolCallId") or "")
        events: list[HarnessEvent] = []
        if not call_id or call_id not in turn.reported_tools:
            use = self.runtime.tool_use(update)
            if call_id:
                turn.reported_tools.add(call_id)
                turn.tool_names[call_id] = str(use.payload.get("name") or "tool")
            events.append(_from(use, line))
        if self.runtime.finished(update):
            if call_id:
                turn.finished_tools.add(call_id)
            name = turn.tool_names.get(call_id) or str(update.get("title") or "tool")
            events.append(_from(self.runtime.tool_result(update, name), line))
        return events

    def _prompt_failure(self, value: dict[str, Any]) -> dict[str, Any] | None:
        """The error the owner reads when the prompt failed or stopped short, else ``None``."""
        error = value.get("error")
        if error is not None:
            if isinstance(error, dict) and error.get("code") == AUTH_REQUIRED_CODE:
                # The sign-in ended (or was revoked) while the session ran.
                return {"text": str(SubscriptionSignInRequired(self.runtime.vendor))}
            lead = f"{self.runtime.agent} could not run the turn: "
            # The lead and as much of the agent's message as an error quotes,
            # cut by the runner once masked.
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
        reason = result.get("stopReason") if isinstance(result, dict) else None
        stopped = _STOPPED.get(str(reason))
        return {"text": stopped.format(agent=self.runtime.agent)} if stopped else None

    def interrupt_turn(self, turn: JsonResidentTurn[AcpRuntime]) -> None:
        """Cancel the running prompt; the agent answers it with ``cancelled``."""
        self._send({"method": "session/cancel", "params": {"sessionId": self.runtime.session_id}})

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


def _from(event: NormalizedEvent, line: str) -> HarnessEvent:
    """The adapter's event, its payload already bounded, as the line's own."""
    return HarnessEvent(event.event_type, dict(event.payload or {}), raw_line=line)


def _error_text(error: object) -> str:
    """A JSON-RPC error's message, whole; never its data, which may hold anything."""
    if isinstance(error, dict):
        return str(error.get("message") or "unknown error")
    return "unknown error"


def _error_message(error: object) -> str:
    """A JSON-RPC error's message, bounded, as an exception quotes it."""
    return _error_text(error)[:_ERROR_MESSAGE_CHARS]


#: What each of the platform's reasoning levels may be called in a session's
#: thinking-level option, in lower case with all but letters dropped: the
#: platform's own name, then those Antigravity gives its levels in the guide to
#: its ACP mode (Low, Medium, High, Extra, Max) and in its model docs (Extra
#: sets "Extra High").
_LEVEL_NAMES: dict[str, tuple[str, ...]] = {
    "low": ("low",),
    "medium": ("medium",),
    "high": ("high",),
    "xhigh": ("xhigh", "extra", "extrahigh"),
    "max": ("max",),
}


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
    """The model ids a session offers: its model option's choices, else the models it lists.

    The same two places :meth:`AcpSession._select_model` sets the model in:
    the ``model`` option, whose choices may be grouped, and ACP's ``models``
    list where a session has no such option.
    """
    options = result.get("configOptions")
    option = _config_option(options if isinstance(options, list) else [], "model")
    if option is not None:
        return [choice["value"] for choice in _choices(option)]
    models = result.get("models")
    available = models.get("availableModels") if isinstance(models, dict) else None
    return [
        entry.get("modelId")
        for entry in (available if isinstance(available, list) else [])
        if isinstance(entry, dict)
    ]


def _choices(option: dict[str, Any]) -> list[dict[str, Any]]:
    """A select option's choices, those in its groups included."""
    found: list[Any] = []
    entries = option.get("options")
    for entry in entries if isinstance(entries, list) else []:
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
    names = _LEVEL_NAMES.get(effort, (_letters(effort),))
    choices = _choices(option)
    for key in ("value", "name"):
        for choice in choices:
            if _letters(choice.get(key)) in names:
                return str(choice["value"])
    return None


def _plan_text(entries: object) -> str:
    """An ACP plan as a checklist, or ``""`` for none."""
    if not isinstance(entries, list):
        return ""
    marks = {"completed": "x", "in_progress": "~"}
    lines = [
        f"- [{marks.get(str(entry.get('status')), ' ')}] {entry.get('content')}"
        for entry in entries
        if isinstance(entry, dict) and entry.get("content")
    ]
    return "Plan:\n" + "\n".join(lines) if lines else ""


__all__ = ["CLIENT_CAPABILITIES", "PROTOCOL_VERSION", "AcpSession", "AcpTurn"]
