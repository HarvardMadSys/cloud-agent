"""Claude Code invocation and observed stream-json event normalization."""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING, Any, override

from cloud_agent_host.bounded_output import HeldOutput
from cloud_agent_host.cli_connection import (
    EMPTY_RUNTIME_MCP_CONFIG,
    ExactBaseUrl,
    MessagesBaseUrl,
    MessagesViaChatUrl,
    RuntimeConnectionUnsupportedError,
    RuntimeMCPConfig,
    SubscriptionBaseUrl,
    compat_launch,
    metered_cli_url,
)
from cloud_agent_host.cli_events.normalized_event import (
    ERROR,
    LIFECYCLE,
    MESSAGE,
    RAW,
    THINKING,
    TOOL_RESULT,
    TOOL_USE,
    USAGE,
    NormalizedEvent,
    _harness_inventory,
    _payload_text,
    content_text,
    context_payload,
    cut_by_runner,
    one_of,
    reported_compaction,
    reported_context_windows,
    session_title_payload,
)
from cloud_agent_host.cli_events.reply_preview import ReplyPreview
from cloud_agent_host.cli_events.unreadable_fields import (
    OPTIONAL_FLAG,
    OPTIONAL_TEXT,
    unreadable,
    unreadable_text,
)
from cloud_agent_host.container.chat_sandbox_models import CLAUDE_MEMORY_DIR
from cloud_agent_host.shortened_record import SHORTENED, ShortenedRecord, shortened_payload
from cloud_agent_shared.event_payloads import parsed_cli_line
from cloud_agent_shared.model_connections import anthropic_base_url
from cloud_agent_shared.protocol_compat import ORIGIN_PLACEHOLDER, TOKEN_PLACEHOLDER
from cloud_agent_shared.runtime_catalog import CLAUDE_CODE
from cloud_agent_shared.sandbox_mcp import SANDBOX_TOOLS_LIMIT_S
from cloud_agent_shared.subscriptions import CLAUDE_SUBSCRIPTION

from ..base import MCP_TOKEN_ENV, AgentRuntime

if TYPE_CHECKING:
    from collections.abc import Callable

#: The first Claude Code that takes ``--system-prompt-snapshot``; an earlier one exits on it.
PROMPT_SNAPSHOT_SINCE = (2, 1, 267)

#: The most an MCP request and a tool's result may take, in ms.
_MCP_TIMEOUT_MS = 1_560_000

#: The tools that have the CLI run a prompt later. It would come between two turns, where
#: nobody sees it or can stop it, and a model connection's relay refuses its requests.
_SCHEDULING_TOOLS = ("CronCreate", "CronDelete", "CronList", "ScheduleWakeup")

#: How Claude Code answers a call it stopped rather than ran to an end: an error result on
#: the wire (2.1.353), though the call did not fail.
CANCELLED_RESULT_PREFIXES = (
    "[Request interrupted by user",
    "The user doesn't want to take this action right now.",
    "<tool_use_error>Cancelled:",
)

#: The CLI's generic refusal also answers one made before the call ran (a hook's denial),
#: so it counts as a stop only with the note the CLI appends to a call stopped as it ran.
STOPPED_WHILE_RUNNING_PREFIX = "The user doesn't want to proceed with this tool use."
STOPPED_WHILE_RUNNING_NOTE = "this call was stopped while running, not refused"

#: How Claude Code answers an edit that would change nothing. The tag is the CLI's own, so
#: a command's output that only quotes the sentence does not match.
NO_CHANGE_RESULT_PREFIX = "<tool_use_error>No changes to make:"


def version_at_least(version: str | None, minimum: tuple[int, ...]) -> bool:
    """Whether ``version`` (``2.1.337``) is ``minimum`` or later; ``False`` when unknown."""
    if not version:
        return False
    try:
        parts = tuple(int(part) for part in version.split("-", 1)[0].split("."))
    except ValueError:
        return False
    return parts >= minimum


#: The model Claude Code names on a message it wrote itself (2.1.337).
_CLI_MODEL = "<synthetic>"
#: What a call's usage says of its input, which is the sum of the three.
_INPUT_COUNTS = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")


def _input_size(source: Any) -> dict[str, int]:
    """The input counts in ``source``'s usage; empty when they come to nothing.

    No request has an empty input, so a zero is a size the endpoint did not report.
    """
    usage = source.get("usage") if isinstance(source, dict) else None
    if not isinstance(usage, dict):
        return {}
    counts = {key: usage[key] for key in _INPUT_COUNTS if type(usage.get(key)) is int}
    return counts if sum(counts.values()) > 0 else {}


class ClaudeCodeRuntime(AgentRuntime):
    """Claude Code headless, over stream-json (``claude -p``)."""

    name = CLAUDE_CODE.name
    binary = "claude"
    vendor_host = "api.anthropic.com"
    definition = CLAUDE_CODE

    #: The ``system`` subtypes stored as milestones. An allowlist, so a counter a CLI
    #: upgrade invents cannot flood the stream.
    MILESTONE_SUBTYPES = frozenset({"init", "compact_boundary"})
    #: System subtypes understood and deliberately not stored: progress counters, and
    #: notices whose substance is already an event or which the driver reads itself. A
    #: ``task_notification`` that a task ended is the exception (:func:`_background_task_end`).
    SILENT_SUBTYPES = frozenset(
        {
            "status",
            "thinking_tokens",
            "task_started",
            "task_progress",
            "task_updated",
            "task_notification",
            "background_tasks_changed",
            "vcs_state_changed",
        }
    )
    #: Top-level types likewise: heartbeats, and the driver's own exchange with the CLI.
    SILENT_TYPES = frozenset(
        {
            "tool_progress",
            "keep_alive",
            "command_lifecycle",
            "control_request",
            "control_response",
            "control_cancel_request",
        }
    )

    #: The window the CLI assumes under ``CLAUDE_CODE_DISABLE_1M_CONTEXT``.
    ASSUMED_CONTEXT_WINDOW = 200_000
    #: The CLI compacts 33,000 tokens before its window is full, and its own instructions and
    #: tools take 20,000 or more. Told a window under this, it would compact every few messages,
    #: or at every one. A model with less is compacted when its provider refuses a request, as
    #: is one of an unknown size.
    MIN_COMPACT_WINDOW = 100_000
    #: A size the CLI's instructions and an answer hardly fit in is taken for a wrong one.
    MIN_CONTEXT_WINDOW = 32_000

    def __init__(self, *, clock: Callable[[], float] | None = None) -> None:
        """Start with nothing reported and no block being written."""
        #: The model's size as its provider lists it, where that is less than the CLI assumes.
        self._listed_window: int | None = None
        self._reported: set[str] = set()
        self._reported_held = HeldOutput("unknown records")
        #: The CLI's own session id, from its ``init`` event.
        self.session_id: str | None = None
        self._preview = ReplyPreview(clock)
        self._message_id: str | None = None
        #: The text block being written: ``<message id>:<block index>``.
        self._text_block: str | None = None
        #: The uuid of the synthetic message a ``compact_boundary`` names as its summary,
        #: until it arrives.
        self._summary_anchor: str | None = None
        #: When the main agent's current content block started streaming.
        self._block_started: float | None = None
        #: The output the main agent's current model call has reported so far, and whether
        #: it has reported the size of its input.
        self._call_output = 0
        self._call_sized = False

    def prepare_live(
        self,
        *,
        workdir: str,
        model: str,
        model_base_url: ExactBaseUrl,
        credential: str,
        mcp_config: RuntimeMCPConfig = EMPTY_RUNTIME_MCP_CONFIG,
        reasoning_effort: str | None = None,
        config_dir: str | None = None,
        resume_session_id: str | None = None,
        cli_version: str | None = None,
        context_length: int | None = None,
    ) -> tuple[list[str], dict[str, str]]:
        """The resident invocation: prompts arrive on stdin, not argv.

        ``cli_version`` is the version this member runs: a retained chat keeps the one it
        started on, so a flag only later versions know is passed only to them. On the
        owner's own Claude subscription the CLI runs on the login stored in ``config_dir``,
        with no key, no URL and nothing that would outrank that login.
        """
        del workdir
        effort = self._check_effort(reasoning_effort)
        subscription = isinstance(model_base_url, SubscriptionBaseUrl)
        if subscription and not config_dir:
            # The CLI would look for a login in a HOME that is not the owner's.
            raise RuntimeConnectionUnsupportedError(
                "a turn on a Claude subscription needs its member's own config dir"
            )
        anthropic_url = "" if subscription else self.inference_base_url(model_base_url)
        translated = isinstance(model_base_url, MessagesViaChatUrl)
        vendor = subscription or self.first_party(anthropic_url)
        # From 2.1.337 any process the session starts finds a socket and token in its
        # environment, and could put a message into the conversation that the model
        # takes for a teammate's request. An older CLI ignores the setting.
        settings = {"crossSessionInbound": "refuse"}
        if config_dir and not vendor:
            # The same directory the CLI reaches through ``config_dir``, whose path names the
            # chat. The system prompt states the path, and a provider reuses what it has
            # already read only while the text is the same.
            settings["autoMemoryDirectory"] = CLAUDE_MEMORY_DIR
        argv = [
            self.binary,
            "-p",
            "--input-format",
            "stream-json",
            # Echoes each message as the CLI reads it into the conversation, which is how
            # one sent into a running turn is known to have landed.
            "--replay-user-messages",
        ]
        if resume_session_id:
            argv += ["--resume", resume_session_id]
        argv += [
            "--model",
            model,
            *(("--effort", effort) if effort else ()),
            "--output-format",
            "stream-json",
            "--verbose",
            "--include-partial-messages",
            # A repository can commit an .mcp.json, whose stdio commands Claude would
            # otherwise start before the first turn with no approval step. Unconditional:
            # an injected server is least expected in a job with none.
            "--strict-mcp-config",
            # Fork siblings share the repository, so its project and local settings are
            # untrusted; only the member's private user settings are loaded.
            "--setting-sources",
            "user",
            "--settings",
            json.dumps(settings),
            # By default the CLI sends the system prompt it recorded on the first request
            # on every resume, even when the new launch passes other instructions.
            *(
                ["--system-prompt-snapshot", "off"]
                if version_at_least(cli_version, PROMPT_SNAPSHOT_SINCE)
                else []
            ),
            # The sandbox is the boundary: a permission prompt inside it could only keep
            # the agent from working.
            "--permission-mode",
            "bypassPermissions",
            # The only MCP servers under --strict-mcp-config; passed even when empty.
            "--mcp-config",
            json.dumps({"mcpServers": self._mcp_endpoints(mcp_config)}),
            # AskUserQuestion and ExitPlanMode ask the owner even in bypassPermissions, over
            # this control channel.
            "--permission-prompt-tool",
            "stdio",
            # An Anthropic server tool, which a Chat Completions upstream has not.
            "--disallowedTools",
            ",".join([*_SCHEDULING_TOOLS, *(["WebSearch"] if translated else [])]),
        ]
        env = {
            "ANTHROPIC_BASE_URL": anthropic_url,
            # Sent as ``x-api-key``, which the connection's check authenticates with too.
            "ANTHROPIC_API_KEY": TOKEN_PLACEHOLDER if translated else credential,
            "MCP_TOOL_TIMEOUT": str(_MCP_TIMEOUT_MS),
            # A five-minute idle timer of its own would abandon a slow tool that is still running.
            "CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT": str(_MCP_TIMEOUT_MS),
            MCP_TOKEN_ENV: mcp_config.credential,
            "ANTHROPIC_MODEL": model,
            "ANTHROPIC_SMALL_FAST_MODEL": model,
            # Every subagent runs the granted model: without FORCE an Agent call's own
            # ``model`` or an agent definition's outranks it (from 2.1.251).
            "CLAUDE_CODE_SUBAGENT_MODEL": model,
            "CLAUDE_CODE_SUBAGENT_MODEL_FORCE": "1",
            # Retries stay inside the native turn; without the watchdog they are bounded.
            "CLAUDE_CODE_MAX_RETRIES": "15",
            "CLAUDE_CODE_RETRY_WATCHDOG": "0",
            # The sandbox reaches the public web, so nothing else stops the CLI phoning
            # home or replacing itself in the middle of a job.
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "DISABLE_TELEMETRY": "1",
            "DISABLE_AUTOUPDATER": "1",
            # Stops the scheduler too: it also runs what a repository's
            # .claude/scheduled_tasks.json lists.
            "CLAUDE_CODE_DISABLE_CRON": "1",
            # Allow loading CLAUDE.md instructions from sub-repositories under /workspace/<dir>.
            "CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD": "1",
        }
        if mcp_config.sandbox:
            # The CLI otherwise gives up on a server's tool list after 30 s, for the life of its
            # process. It has one limit for every server, so a relay that accepts a connection
            # and never answers holds the first message this long too, in these chats only.
            env["MCP_TIMEOUT"] = str(SANDBOX_TOOLS_LIMIT_S * 1000)
        if config_dir:
            # In the retained container layer, so docker stop/start can resume sessions.
            env["CLAUDE_CONFIG_DIR"] = config_dir
        if subscription:
            # Every one of these outranks the stored login or moves it to another host.
            for name in CLAUDE_SUBSCRIPTION.clear_env:
                env.pop(name, None)
            return argv, env
        # Behind a base URL of its own the CLI keeps the defaults it had before 2.1.337,
        # which its owner's own plan leaves to it
        # (tests/external/test_claude_context_window.py, test_claude_launch_surface.py).
        #
        # The pinned CLI assumes a 1M window for a model id it does not know, and would
        # compact only near it, past what most upstreams take.
        env["CLAUDE_CODE_DISABLE_1M_CONTEXT"] = "1"
        env.update(self._window_env(context_length))
        # Every tool up front, except on Anthropic's own API: the CLI otherwise defers most
        # behind a tool search, which the helper refuses and an unknown model may never run.
        if not vendor:
            env["ENABLE_TOOL_SEARCH"] = "false"
            # The system prompt otherwise opens with a line that varies with the chat's first
            # message. Anthropic's own API drops that line; another provider reads it, and
            # then has to read all that follows again.
            env["CLAUDE_CODE_ATTRIBUTION_HEADER"] = "0"
            # A model may think for long while its provider only sends pings. The CLI would
            # ask, and pay, again after ten minutes of them. This is the longest it allows, so
            # the translator's limit comes first, with its reason. When nothing arrives at all,
            # other limits of the CLI still end the wait after five to ten minutes.
            env["CLAUDE_STREAM_IDLE_TIMEOUT_MS"] = "1800000"
        # Its task list on every model, which the chat's activity overview reads.
        env["CLAUDE_CODE_ENABLE_TODO_TOOLS"] = "1"
        if isinstance(model_base_url, MessagesViaChatUrl):
            return compat_launch(
                argv,
                env,
                model_base_url,
                credential,
                model=model,
                reasoning_effort=reasoning_effort,
            )
        return argv, env

    def _window_env(self, length: int | None) -> dict[str, str]:
        """What makes the CLI compact before ``length`` tokens are full, and remember that size.

        The CLI takes the first name for a model it does not know, and only the second for one
        it does. A size from the assumed one up changes nothing.
        """
        if length is None or not self.MIN_CONTEXT_WINDOW <= length < self.ASSUMED_CONTEXT_WINDOW:
            return {}
        self._listed_window = length
        if length < self.MIN_COMPACT_WINDOW:
            return {}
        names = ("CLAUDE_CODE_MAX_CONTEXT_TOKENS", "CLAUDE_CODE_AUTO_COMPACT_WINDOW")
        return dict.fromkeys(names, str(length))

    def _context_window_fields(self, event: dict[str, Any]) -> dict[str, Any]:
        """The context window each model of this query ran under, when reported.

        The CLI reports the window it assumes, which can be more than the model has. All of
        them ran the granted model.
        """
        windows = reported_context_windows(event.get("modelUsage"))
        if windows and self._listed_window:
            windows = {name: min(size, self._listed_window) for name, size in windows.items()}
        return {"context_windows": windows} if windows else {}

    @classmethod
    def _mcp_endpoints(cls, config: RuntimeMCPConfig) -> dict[str, dict[str, Any]]:
        """The MCP endpoints in Claude Code's own dialect.

        The CLI expands the token's reference from its environment, so the token is in no
        process argument.
        """
        return {
            server_id: {
                "type": "http",
                "url": url,
                "timeout": _MCP_TIMEOUT_MS,
                "headers": {"Authorization": f"Bearer ${{{MCP_TOKEN_ENV}}}"},
            }
            for server_id, url in cls.relay_urls(config).items()
        }

    @staticmethod
    def inference_base_url(model_base_url: ExactBaseUrl) -> str:
        """``ANTHROPIC_BASE_URL``: the connection's without one trailing ``/v1``.

        The SDK appends ``/v1/messages``. This is the last stop before a key reached a
        protocol it is not for.
        """
        if isinstance(model_base_url, MessagesBaseUrl):
            url = anthropic_base_url(str(model_base_url))
            return metered_cli_url(url) if model_base_url.metered else url
        if isinstance(model_base_url, MessagesViaChatUrl):
            return ORIGIN_PLACEHOLDER
        raise RuntimeConnectionUnsupportedError(
            "Claude Code speaks Anthropic Messages, which this connection does not offer"
        )

    @staticmethod
    def user_message_line(text: str, *, message_id: str | None = None) -> str:
        """One stdin line carrying one user turn, in the CLI's wire shape.

        For a ``message_id``, a UUID, the CLI writes ``command_lifecycle`` records that say
        when it queued the message and when it started on it.

        The control plane refuses a message that would drop the session. One that gets here
        all the same goes behind a space, with which the CLI reads it as text.
        """
        if CLAUDE_CODE.resets_session(text):
            text = f" {text}"
        return json.dumps(
            {
                "type": "user",
                "message": {"role": "user", "content": [{"type": "text", "text": text}]},
                **({"uuid": message_id} if message_id else {}),
            }
        )

    @override
    def overdue_previews(self) -> list[dict[str, Any]]:
        return self._preview.overdue()

    @override
    def start_turn(self) -> None:
        # The answer to a Stop can end a turn ahead of the ``result`` of what it was writing.
        self._preview.clear()
        self._message_id = self._text_block = self._block_started = None

    def shorten_line(self, start: str) -> ShortenedRecord:
        """Any record less its large values.

        A tool's result holds the file it read, or the text it changed, twice.
        """
        del start
        return ShortenedRecord()

    def parse_event(self, line: str) -> NormalizedEvent | None:
        """Normalize one stream-json line."""
        line = line.strip()
        if not line:
            return None
        try:
            event = parsed_cli_line(line)
        except json.JSONDecodeError:
            return self._raw(line, "not json")
        if not isinstance(event, dict):
            return self._raw(line, "not an object")
        found = self._from_record(line, event)
        if found is None or not event.get(SHORTENED):
            return found
        return NormalizedEvent(found.event_type, shortened_payload(found.payload))

    def _from_record(self, line: str, event: dict[str, Any]) -> NormalizedEvent | None:
        """Normalize one stream-json record."""
        kind = event.get("type")
        if kind == "system":
            return self._from_system(line, event)
        if kind == "stream_event":
            return self._from_stream(event)
        if kind == "assistant":
            return self._from_assistant(line, event)
        if kind == "user":
            return self._from_user(event)
        if kind == "rate_limit_event":
            return NormalizedEvent(
                LIFECYCLE, {"phase": "rate_limit", "info": event.get("rate_limit_info")}
            )
        if kind == "result":
            self._preview.clear()
            self._message_id = self._text_block = None
            return self._from_result(event)
        if one_of(kind, self.SILENT_TYPES):
            return None
        return self._report_once(line, f"unknown type {kind!r}")

    def _report_once(self, line: str, reason: str) -> NormalizedEvent | None:
        """A raw diagnostic for the first line of its kind this run, then nothing.

        So a line nobody has classified is discoverable, and an unclassified counter or
        heartbeat is not stored once per emission.
        """
        if reason in self._reported:
            return None
        self._reported_held.hold(reason)
        self._reported.add(reason)
        return self._raw(line, reason)

    def _from_system(self, line: str, event: dict[str, Any]) -> NormalizedEvent | None:
        """A ``type: "system"`` line: a milestone, a retry notice, or telemetry."""
        subtype = str(event.get("subtype") or "system").strip() or "system"
        if subtype == "api_retry":
            # Each notice describes a new request attempt and its wait.
            return NormalizedEvent(
                LIFECYCLE,
                {
                    "phase": "api_retry",
                    "attempt": event.get("attempt"),
                    "max_retries": event.get("max_retries"),
                    "retry_delay_ms": event.get("retry_delay_ms"),
                    "error_status": event.get("error_status"),
                },
            )
        if subtype == "task_notification":
            return _background_task_end(event)
        if subtype == "session_title_changed":
            # A name its owner gave with ``/rename``, or the one a resumed session had.
            named = session_title_payload(event.get("title"))
            return NormalizedEvent(LIFECYCLE, named) if named else None
        if subtype in self.SILENT_SUBTYPES:
            return None
        if subtype not in self.MILESTONE_SUBTYPES:
            return self._report_once(line, f"unclassified system subtype {subtype!r}")
        # A subagent's init names a narrower menu, and its event says nowhere whose it is.
        harness: dict[str, Any] | None = None
        if subtype == "init" and not event.get("parent_tool_use_id"):
            captured = event.get("session_id")
            if isinstance(captured, str) and captured.strip():
                self.session_id = captured.strip()
            harness = _harness_inventory(event)
        payload: dict[str, Any] = {
            "phase": subtype,
            "model": event.get("model"),
            "runtime_version": event.get("claude_code_version"),
            "session_id": self.session_id,
        }
        if harness is not None:
            payload["harness"] = harness
        payload.update(_compaction_fields(subtype, event))
        self._summary_anchor = _summary_anchor(subtype, event) or self._summary_anchor
        return NormalizedEvent(LIFECYCLE, payload)

    def _from_stream(self, event: dict[str, Any]) -> NormalizedEvent | None:
        """Preview the answer text the model is writing, and report its output count.

        Everything else is dropped: the CLI repeats the complete content in ``assistant``
        lines. A subagent's text is not the conversation's answer.
        """
        stream = event.get("event")
        if not isinstance(stream, dict) or event.get("parent_tool_use_id"):
            return None
        kind = stream.get("type")
        index = stream.get("index")
        if kind == "message_start":
            message = stream.get("message")
            message_id = message.get("id") if isinstance(message, dict) else None
            self._message_id = str(message_id) if message_id else None
            self._text_block = None
            self._call_output = 0
            self._call_sized = bool(_input_size(message))
            return None
        if kind == "message_delta":
            return self._call_usage(stream)
        if kind == "content_block_start":
            self._block_started = time.monotonic()
            block = stream.get("content_block")
            is_text = isinstance(block, dict) and block.get("type") == "text"
            self._text_block = (
                f"{self._message_id}:{index}"
                if is_text and self._message_id and isinstance(index, int)
                else None
            )
            return None
        delta = stream.get("delta")
        if (
            kind != "content_block_delta"
            or self._text_block is None
            or self._text_block != f"{self._message_id}:{index}"
            or not isinstance(delta, dict)
            or delta.get("type") != "text_delta"
        ):
            return None
        piece = self._preview.add(self._text_block, str(delta.get("text") or ""))
        return NormalizedEvent(RAW, piece) if piece else None

    def _call_usage(self, stream: dict[str, Any]) -> NormalizedEvent | None:
        """A ``usage`` event carrying the main agent's call's output so far.

        The ``assistant`` lines repeat the usage the call reported as it began, with no
        output yet; the cumulative count arrives in the call's ``message_delta`` lines.
        Under the blocks' ``usage_id`` it raises the call's output in the running stats
        before the turn's ``result``. A gateway's delta may also restate the input, which
        is left out unless the call began without one: an endpoint translated from chat
        completions counts the input only as the answer ends. A subagent's stream is not
        forwarded.
        """
        if self._message_id is None:
            return None
        size = {} if self._call_sized else _input_size(stream)
        usage = stream.get("usage")
        output = usage.get("output_tokens") if isinstance(usage, dict) else None
        if type(output) is int and output > self._call_output:
            self._call_output = output
        elif not size:
            return None
        self._call_sized = self._call_sized or bool(size)
        return NormalizedEvent(
            USAGE,
            {
                "usage": {**size, "output_tokens": self._call_output},
                "usage_id": self._message_id,
            },
        )

    def _from_assistant(self, line: str, event: dict[str, Any]) -> NormalizedEvent:
        """Map an assistant turn to its most significant block."""
        message = event.get("message") or {}
        blocks = (message.get("content") or []) if isinstance(message, dict) else None
        if not isinstance(blocks, list):
            return self._raw(line, "assistant message without content blocks")
        # A message the CLI wrote itself, such as an API error, is no model call: its counts
        # are all 0.
        written_by_cli = message.get("model") == _CLI_MODEL
        usage = None if written_by_cli else message.get("usage") or None
        # Parallel tools are separate lines of one response, each repeating its usage: the
        # identity counts it once.
        usage_fields = {"usage": usage, "usage_id": message.get("id")}
        parent_tool_use_id = event.get("parent_tool_use_id")
        if isinstance(parent_tool_use_id, str) and parent_tool_use_id:
            # The enclosing Task/Agent call owns these blocks.
            usage_fields["parent_tool_use_id"] = parent_tool_use_id
        elif self._block_started is not None:
            # The CLI writes a block's complete line as the block ends.
            usage_fields["block_ms"] = int((time.monotonic() - self._block_started) * 1000)
            self._block_started = None
        for block in blocks:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                return NormalizedEvent(
                    TOOL_USE,
                    {
                        "name": block.get("name"),
                        "id": block.get("id"),
                        "input": block.get("input"),
                        **usage_fields,
                    },
                )
            if block.get("type") == "thinking":
                return NormalizedEvent(
                    THINKING, {"text": block.get("thinking") or "", **usage_fields}
                )
        text = "".join(
            block["text"]
            for block in blocks
            if isinstance(block, dict)
            and block.get("type") == "text"
            and isinstance(block.get("text"), str)
        )
        payload: dict[str, Any] = {"text": text, **usage_fields}
        preview_id = self._text_block
        if (
            preview_id is not None
            and not event.get("parent_tool_use_id")
            and preview_id.startswith(f"{message.get('id')}:")
        ):
            # The complete line comes before the block's stop event, so it is this block.
            payload["preview_id"] = preview_id
            self._preview.finish(preview_id)
            self._text_block = None
        return NormalizedEvent(MESSAGE, payload)

    def _from_user(self, event: dict[str, Any]) -> NormalizedEvent | None:
        """Map a tool result echoed back into the conversation."""
        if event.get("isReplay"):
            # A user message the CLI read from stdin, which the driver accounts for.
            return None
        summary = self._compaction_summary(event)
        if summary is not None:
            return summary
        blocks = _record_content(event)
        parent_tool_use_id = event.get("parent_tool_use_id")
        parent_fields = (
            {"parent_tool_use_id": parent_tool_use_id}
            if isinstance(parent_tool_use_id, str) and parent_tool_use_id
            else {}
        )
        # A native tool's structured result, such as TaskCreate's assigned task ID.
        structured_output = event.get("tool_use_result")
        result_fields = (
            {"structured_output": structured_output}
            if isinstance(structured_output, (dict, list))
            else {}
        )
        for block in blocks if isinstance(blocks, list) else []:
            if isinstance(block, dict) and block.get("type") == "tool_result":
                content = block.get("content")
                is_error = bool(block.get("is_error"))
                return NormalizedEvent(
                    TOOL_RESULT,
                    {
                        "tool_use_id": block.get("tool_use_id"),
                        "is_error": is_error,
                        "content": _payload_text(content),
                        **_result_status_fields(is_error, content),
                        **parent_fields,
                        **result_fields,
                    },
                )
        injected = content_text(blocks)
        if injected.strip():
            # Neither the owner's message nor a tool result: text the CLI itself added to
            # the conversation, such as a skill's body or an interrupt marker.
            flags = [name for name in ("isSynthetic", "isMeta") if event.get(name)]
            return NormalizedEvent(
                LIFECYCLE,
                context_payload(
                    injected,
                    phase="context_injection",
                    source="claude_user_line",
                    label=",".join(flags) or "user_line",
                    **parent_fields,
                ),
            )
        return NormalizedEvent(RAW, {"text": "user turn without a tool result"})

    def _compaction_summary(self, event: dict[str, Any]) -> NormalizedEvent | None:
        """The summary a compaction carries forward, from the message its boundary names."""
        anchor = self._summary_anchor
        if not anchor or event.get("uuid") != anchor or not event.get("isSynthetic"):
            return None
        self._summary_anchor = None
        text = content_text(_record_content(event))
        return NormalizedEvent(LIFECYCLE, context_payload(text, phase="compaction_summary"))

    def _from_result(self, event: dict[str, Any]) -> NormalizedEvent:
        """Map the terminal result line."""
        # Supersedes the usage each call's own records reported since the last result.
        usage_fields = {"usage": event.get("usage") or None, "usage_scope": "attempt"}
        # An outcome that cannot be read may have been an error.
        problem = unreadable(event, "is_error", *OPTIONAL_FLAG) or unreadable(
            event, "terminal_reason", *OPTIONAL_TEXT
        )
        if problem or event.get("is_error") or event.get("terminal_reason") == "api_error":
            # An API failure arrives as subtype "success" with the reason in ``result``; the
            # error subtypes carry it in ``errors`` instead (2.1.220).
            errors = event.get("errors")
            reasons = [str(item) for item in errors if item] if isinstance(errors, list) else []
            text = (
                (unreadable_text(problem) if problem else "")
                or str(event.get("result") or "")
                or "; ".join(reasons)
                or str(event.get("subtype") or "")
            )
            return NormalizedEvent(
                ERROR,
                cut_by_runner(
                    {
                        "subtype": event.get("subtype"),
                        "terminal_reason": event.get("terminal_reason"),
                        "api_error_status": event.get("api_error_status"),
                        "text": text,
                        **usage_fields,
                        **self._context_window_fields(event),
                    },
                    text=2000,
                ),
            )
        return NormalizedEvent(
            LIFECYCLE,
            {
                "phase": "result",
                "text": str(event.get("result") or ""),
                **usage_fields,
                "num_turns": event.get("num_turns"),
                # Observability only: nothing trusts a number the agent computed.
                "reported_cost_usd": event.get("total_cost_usd"),
                **self._context_window_fields(event),
            },
        )


def _compaction_fields(subtype: str, event: dict[str, Any]) -> dict[str, Any]:
    """What a ``compact_boundary`` says of the compaction's trigger and sizes."""
    if subtype != "compact_boundary":
        return {}
    metadata = event.get("compact_metadata")
    if not isinstance(metadata, dict):
        return {}
    report = reported_compaction(
        trigger=metadata.get("trigger"),
        pre_tokens=metadata.get("pre_tokens"),
        post_tokens=metadata.get("post_tokens"),
    )
    return {"compaction": report} if report else {}


#: How Claude Code says a background task ended.
BACKGROUND_TASK_END_STATUSES = frozenset({"completed", "failed", "stopped", "killed"})
#: Characters kept of a task's or a call's id.
BACKGROUND_TASK_ID_CHARS = 128


def _background_task_end(event: dict[str, Any]) -> NormalizedEvent | None:
    """A background task's end, which nothing else the platform stores records.

    A background command's result only says it started. A notice with no end status (a
    Monitor's event) and a subagent's own notice stay silent.
    """
    task_id = event.get("task_id")
    status = event.get("status")
    if (
        event.get("parent_tool_use_id")
        or not isinstance(task_id, str)
        or not task_id.strip()
        or not isinstance(status, str)
        or status not in BACKGROUND_TASK_END_STATUSES
    ):
        return None
    payload: dict[str, Any] = {
        "phase": "background_task_ended",
        "task_id": task_id[:BACKGROUND_TASK_ID_CHARS],
        "status": status,
    }
    tool_use_id = event.get("tool_use_id")
    if isinstance(tool_use_id, str) and tool_use_id:
        payload["tool_use_id"] = tool_use_id[:BACKGROUND_TASK_ID_CHARS]
    return NormalizedEvent(LIFECYCLE, payload)


def _summary_anchor(subtype: str, event: dict[str, Any]) -> str | None:
    """The uuid of the message a compaction boundary names as its summary."""
    if subtype != "compact_boundary":
        return None
    metadata = event.get("compact_metadata")
    segment = metadata.get("preserved_segment") if isinstance(metadata, dict) else None
    anchor = segment.get("anchor_uuid") if isinstance(segment, dict) else None
    return anchor if isinstance(anchor, str) and anchor else None


def _result_status_fields(is_error: bool, content: Any) -> dict[str, Any]:
    """``native_tool_status`` for an error result that is no failure of the call.

    ``cancelled`` for a call that was stopped, ``skipped`` for an edit with nothing to change.
    """
    if not is_error:
        return {}
    text = content_text(content).lstrip()
    if text.startswith(CANCELLED_RESULT_PREFIXES) or (
        text.startswith(STOPPED_WHILE_RUNNING_PREFIX) and STOPPED_WHILE_RUNNING_NOTE in text
    ):
        return {"native_tool_status": "cancelled"}
    if text.startswith(NO_CHANGE_RESULT_PREFIX):
        return {"native_tool_status": "skipped"}
    return {}


def _record_content(event: dict[str, Any]) -> Any:
    """The content of the message ``event`` carries, or ``None`` for no message."""
    message = event.get("message")
    return message.get("content") if isinstance(message, dict) else None
