"""pi wrapper invocation and observed JSON event normalization."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, override

from cloud_agent_host.bounded_output import HeldOutput
from cloud_agent_host.cli_connection import EMPTY_RUNTIME_MCP_CONFIG, ExactBaseUrl, RuntimeMCPConfig
from cloud_agent_host.cli_events.normalized_event import (
    CONTEXT_TEXT_CHARS,
    ERROR,
    LIFECYCLE,
    MESSAGE,
    RAW,
    THINKING,
    TOOL_RESULT,
    TOOL_USE,
    USAGE,
    NormalizedEvent,
    _payload_text,
    content_text,
    context_payload,
    cut_by_runner,
    one_of,
    reported_compaction,
)
from cloud_agent_host.cli_events.reply_preview import ReplyPreview
from cloud_agent_host.cli_events.unreadable_fields import (
    OPTIONAL_LIST,
    OPTIONAL_TEXT,
    unreadable,
    unreadable_text,
)
from cloud_agent_shared.event_payloads import parsed_cli_line
from cloud_agent_shared.runtime_catalog import PI

from ..base import AgentRuntime, merged_mcp_server

if TYPE_CHECKING:
    from collections.abc import Callable


#: The reviewed MCP bridge, shipped in the sandbox image and loaded explicitly: pi has no
#: MCP client of its own at the pinned version, and 1.x's built-in one stays off under
#: ``--no-extensions``, so nothing a repository commits starts a server.
PI_MCP_BRIDGE = "/usr/local/libexec/pi-mcp-bridge.ts"


#: The error of a turn whose last answer the model did not finish, as for an ACP agent.
_CUT_OFF = "pi stopped: the answer reached the model's output limit."


class PiRuntime(AgentRuntime):
    """The pi coding agent, through the image's ``pi-freeinference`` wrapper.

    pi ignores ``OPENAI_BASE_URL``: the wrapper writes a custom provider into its
    ``models.json`` from this environment, then execs the real CLI. The event mapping comes
    from recorded runs (``tests/fixtures/agent_runtime_streams``).
    """

    name = PI.name
    binary = "pi-freeinference"
    definition = PI

    #: The sub-events that carry a completed block; the deltas that built it are dropped,
    #: and answer text deltas only feed the batched preview.
    _BLOCK_END_KINDS = frozenset({"thinking_end", "text_end", "toolcall_end"})

    #: Recognized and deliberately not emitted: each repeats what a ``*_end`` or a
    #: ``toolResult`` message reports, or is newer pi's own bookkeeping.
    _SILENT_KINDS = frozenset(
        {
            "agent_start",
            "turn_start",
            "turn_end",
            "message_start",
            "tool_execution_start",
            "tool_execution_update",
            "tool_execution_end",
            "agent_settled",
            "auto_retry_end",
            "entry_appended",
        }
    )

    def __init__(self, *, clock: Callable[[], float] | None = None) -> None:
        """Remember pi's native session id and this run's preview state."""
        self._reported_subtypes: set[str] = set()
        self._reported_held = HeldOutput("unknown records")
        self.session_id: str | None = None
        self._preview = ReplyPreview(clock)
        # pi gives its messages no id of its own: counting them gives each text block a
        # preview id that its ``text_end`` can name again.
        self._message_no = 0
        # How the run's last answer ended, for an ``agent_end`` that came without its messages.
        self._last_answer: list[dict[str, Any]] = []
        # The completed blocks waiting for the ``message_end`` that names their response, as
        # JSON: decoded, a tool's input can take many times the memory.
        self._blocks: list[str] = []
        self._blocks_held = HeldOutput("unfinished message")

    def prepare_live(
        self,
        *,
        workdir: str,
        model: str,
        model_base_url: ExactBaseUrl,
        credential: str,
        mcp_config: RuntimeMCPConfig = EMPTY_RUNTIME_MCP_CONFIG,
        reasoning_effort: str | None = None,
        session_state_dir: str | None = None,
        resume_session_id: str | None = None,
        activation_dir: str | None = None,
    ) -> tuple[list[str], dict[str, str]]:
        """Build pi's bidirectional JSONL RPC process."""
        del workdir
        effort = self._check_effort(reasoning_effort)
        env = {
            **self._wrapper_env(model_base_url, credential, mcp_config),
            # The wrapper lists the model under the provider it writes.
            "PI_GATEWAY_MODEL": model,
            # The provider config holds the turn's credential, so it stays on tmpfs.
            "PI_CODING_AGENT_DIR": activation_dir or "/run/agent-activation/pi",
            # jiti and Node (pi 1.x) otherwise keep compile caches in /tmp, which every
            # member shares: no member's pi may run code another compiled.
            "JITI_FS_CACHE": "false",
            "NODE_DISABLE_COMPILE_CACHE": "1",
        }
        argv = [
            self.binary,
            "--provider",
            "freeinference",
            "--model",
            model,
            "--mode",
            "rpc",
            # Disables discovery entirely: a project's `.pi/extensions/` runs code, and
            # could add MCP servers. The explicit `-e` is the only way in.
            "--no-extensions",
            "-e",
            PI_MCP_BRIDGE,
        ]
        if session_state_dir:
            argv += ["--session-dir", session_state_dir]
            if resume_session_id:
                argv += ["--session", resume_session_id]
        if effort is not None:
            argv += ["--thinking", effort]
            # `--thinking` alone is a no-op: the wrapper must declare the model as a
            # reasoning one. Only with an effort, since pi then sends `medium` at Auto.
            env["PI_GATEWAY_REASONING"] = "1"
        return argv, env

    def shorten_line(self, start: str) -> str | None:
        """An ``agent_end`` or ``turn_end`` without its messages, images included.

        Each is on a ``message_end`` line of its own before it. Those of a whole run pass the
        limit together once the agent has looked at several images.
        """
        for kind in ("agent_end", "turn_end"):
            if start.startswith(f'{{"type":"{kind}",'):
                return json.dumps({"type": kind})
        return None

    @override
    def overdue_previews(self) -> list[dict[str, Any]]:
        return self._preview.overdue()

    @override
    def start_turn(self) -> None:
        # A turn stopped in the wait before a retry, or whose run ended without a word, has no
        # last ``agent_end``.
        self._preview.clear()
        self._blocks = []
        self._blocks_held.clear()

    def parse_events(self, line: str) -> list[NormalizedEvent]:
        """Every event one line stands for, in order.

        From pi 0.84.0 a block's ``*_end`` no longer carries the message, whose
        ``responseId`` first appears on its ``message_end``: such blocks are held until
        then, since that id is what groups a response's events.
        """
        line = line.strip()
        if not line:
            return []
        try:
            event = parsed_cli_line(line)
        except json.JSONDecodeError:
            return [self._raw(line, "not json")]
        if not isinstance(event, dict):
            return [self._raw(line, "not an object")]
        if event.get("type") == "agent_start":
            self._last_answer = []
        if event.get("type") == "message_end":
            return self._from_message_end(event, line)
        if event.get("type") == "agent_end":
            return self._from_agent_end(event)
        mapped = self._map(event, line)
        return [mapped] if mapped is not None else []

    def _map(self, event: dict[str, Any], line: str) -> NormalizedEvent | None:
        kind = event.get("type")
        if kind == "session":
            captured = event.get("id")
            if isinstance(captured, str) and captured.strip():
                self.session_id = captured.strip()
            return NormalizedEvent(
                LIFECYCLE,
                {
                    "phase": "init",
                    "session_id": self.session_id,
                    # The session format's version; pi's own is not on the wire.
                    "session_format": event.get("version"),
                },
            )
        if kind == "message_update":
            return self._from_message_update(event, line)
        if kind == "message_start":
            self._message_no += 1
            return None
        if kind == "auto_retry_start":
            # As Claude Code's. The failed attempt leaves no other trace once a retry succeeds.
            retry = {
                "phase": "api_retry",
                "attempt": event.get("attempt"),
                "max_retries": event.get("maxAttempts"),
                "retry_delay_ms": event.get("delayMs"),
                "message": _payload_text(event.get("errorMessage")),
            }
            return NormalizedEvent(LIFECYCLE, cut_by_runner(retry, message=500))
        if one_of(kind, self._SILENT_KINDS):
            return None
        if one_of(kind, {"compaction_start", "compaction_end"}):
            return _compaction_event(event)
        return self._raw(line, f"unknown type {kind!r}")

    def _from_agent_end(self, event: dict[str, Any]) -> list[NormalizedEvent]:
        """The outcome of a run, unless pi is about to run it again (from 0.75.4)."""
        if event.get("willRetry") is True:
            return []
        self._preview.clear()
        # A message whose ``message_end`` never came still shows what it completed.
        released = self._release_blocks({})
        failure = self.agent_error(event)
        if failure is not None:
            return [*released, NormalizedEvent(ERROR, cut_by_runner({"text": failure}, text=4000))]
        return [*released, NormalizedEvent(LIFECYCLE, {"phase": "result"})]

    def agent_error(self, event: dict[str, Any]) -> str | None:
        """The final assistant message's error, whole; an outcome that cannot be read is one."""
        messages = event.get("messages", self._last_answer)
        if not isinstance(messages, list):
            problem = unreadable(event, "messages", *OPTIONAL_LIST)
            return unreadable_text(problem) if problem else None
        for message in reversed(messages):
            if not isinstance(message, dict):
                return unreadable_text("one of its messages is not an object")
            problem = unreadable(message, "role", str)
            if problem is None and message.get("role") == "assistant":
                problem = unreadable(message, "stopReason", *OPTIONAL_TEXT)
            if problem is not None:
                return unreadable_text(problem)
            if message.get("role") == "assistant":
                if one_of(message.get("stopReason"), {"error", "aborted"}):
                    return _payload_text(message.get("errorMessage") or "Pi agent turn failed")
                if message.get("stopReason") == "length":
                    # pi goes on by itself after a cut tool call, so only a last answer counts.
                    return _CUT_OFF
                return None
        return None

    def _from_message_update(self, event: dict[str, Any], line: str) -> NormalizedEvent | None:
        """Map a completed content block; drop the deltas that built it."""
        update = event.get("assistantMessageEvent")
        if not isinstance(update, dict):
            return self._raw(line, "message_update without an assistantMessageEvent")
        subtype = str(update.get("type") or "")
        if subtype == "text_delta":
            piece = self._preview.add(self._preview_id(update), str(update.get("delta") or ""))
            return NormalizedEvent(RAW, piece) if piece else None
        if subtype.endswith(("_start", "_delta")):
            return None
        if subtype not in self._BLOCK_END_KINDS:
            # Kept once, so a new block kind is discoverable without flooding the log.
            if subtype in self._reported_subtypes:
                return None
            self._reported_held.hold(subtype)
            self._reported_subtypes.add(subtype)
            return self._raw(line, f"unclassified message_update subtype {subtype!r}")

        mapped = self._completed_block(subtype, update, event, line)
        if mapped.event_type != RAW and not isinstance(event.get("message"), dict):
            block = json.dumps([mapped.event_type, mapped.payload])
            self._blocks_held.hold(block)
            self._blocks.append(block)
            return None
        return mapped

    def _release_blocks(self, response: dict[str, str]) -> list[NormalizedEvent]:
        """The blocks held so far, as part of ``response``."""
        blocks, self._blocks = self._blocks, []
        self._blocks_held.clear()
        return [
            NormalizedEvent(event_type, {**payload, **response})
            for event_type, payload in map(json.loads, blocks)
        ]

    def _completed_block(
        self, subtype: str, update: dict[str, Any], event: dict[str, Any], line: str
    ) -> NormalizedEvent:
        response = self._response_identity(event)
        if subtype == "thinking_end":
            return NormalizedEvent(
                THINKING,
                cut_by_runner(
                    {"text": _payload_text(update.get("content")), **response}, text=4000
                ),
            )
        if subtype == "text_end":
            preview_id = self._preview_id(update)
            self._preview.finish(preview_id)
            return NormalizedEvent(
                MESSAGE,
                {
                    "text": _payload_text(update.get("content")),
                    "preview_id": preview_id,
                    **response,
                },
            )
        tool_call = update.get("toolCall")
        if not isinstance(tool_call, dict):
            return self._raw(line, "toolcall_end without a toolCall")
        return NormalizedEvent(
            TOOL_USE,
            {
                "name": tool_call.get("name"),
                "id": tool_call.get("id"),
                "input": tool_call.get("arguments"),
                # The bridge registers a relay tool as `session__<alias>__<tool>`.
                **merged_mcp_server(tool_call.get("name"), separator="__"),
                **response,
            },
        )

    @staticmethod
    def _response_identity(event: dict[str, Any]) -> dict[str, str]:
        """Name the provider response a message belongs to, when pi recorded it.

        It is the id of the measured request, as Claude Code's ``message.id`` is.
        """
        message = event.get("message")
        response_id = message.get("responseId") if isinstance(message, dict) else None
        return {"usage_id": response_id} if isinstance(response_id, str) and response_id else {}

    def _preview_id(self, update: dict[str, Any]) -> str:
        return f"message-{self._message_no}:{update.get('contentIndex')}"

    def _from_message_end(self, event: dict[str, Any], line: str) -> list[NormalizedEvent]:
        """Map the end of a message; an assistant's releases the blocks held for it."""
        message = event.get("message")
        if not isinstance(message, dict):
            return [self._raw(line, "message_end without a message")]
        role = message.get("role")
        if role == "assistant":
            kept = ("role", "stopReason", "errorMessage")
            self._last_answer = [{key: message[key] for key in kept if key in message}]
            response = self._response_identity(event)
            released = self._release_blocks(response)
            usage = message.get("usage")
            if not isinstance(usage, dict):
                return released
            return [
                *released,
                NormalizedEvent(
                    USAGE,
                    {
                        "input_tokens": usage.get("input"),
                        "output_tokens": usage.get("output"),
                        "cache_read_tokens": usage.get("cacheRead"),
                        "cache_write_tokens": usage.get("cacheWrite"),
                        "total_tokens": usage.get("totalTokens"),
                        "model": message.get("model"),
                        "text": (
                            f"{usage.get('input', 0)} in / {usage.get('output', 0)} out tokens"
                        ),
                        **response,
                    },
                ),
            ]
        mapped = self._from_other_message_end(message, line)
        return [mapped] if mapped is not None else []

    def _from_other_message_end(self, message: dict[str, Any], line: str) -> NormalizedEvent | None:
        role = message.get("role")
        if role == "toolResult":
            return NormalizedEvent(
                TOOL_RESULT,
                cut_by_runner(
                    {
                        "tool_use_id": message.get("toolCallId"),
                        "name": message.get("toolName"),
                        # Nothing else in the stream carries `isError`.
                        "is_error": bool(message.get("isError")),
                        "content": _payload_text(message.get("content")),
                        **_exit_code(message),
                    },
                    content=4000,
                ),
            )
        if one_of(role, {"user", "system"}):
            return None  # The prompt echoed back, and pi's own system prompt.
        if role == "custom":
            return NormalizedEvent(
                LIFECYCLE,
                context_payload(
                    content_text(message.get("content")),
                    phase="context_injection",
                    source="pi_custom_message",
                    label=str(message.get("customType") or "custom")[:120],
                ),
            )
        return self._raw(line, f"message_end with unknown role {role!r}")


#: How pi's ``bash`` tool ends the result of a command that failed, after any output.
_EXIT_LINE = re.compile(r"(?:^|\n)Command exited with code (\d{1,9})$")


def _exit_code(message: dict[str, Any]) -> dict[str, int]:
    """The exit code of a failed command, read before a long result loses its end."""
    if message.get("isError") is not True or message.get("toolName") != "bash":
        return {}
    stated = _EXIT_LINE.search(content_text(message.get("content")))
    return {"exit_code": int(stated[1])} if stated else {}


def _compaction_event(event: dict[str, Any]) -> NormalizedEvent:
    """Map pi's report of a compaction starting or ending.

    One that happened is the same ``compact_boundary`` milestone Claude Code reports; one
    that was aborted or will be retried is a diagnostic.
    """
    result = event.get("result")
    result = result if isinstance(result, dict) else {}
    report = reported_compaction(trigger=event.get("reason"), pre_tokens=result.get("tokensBefore"))
    if event.get("type") == "compaction_start":
        return NormalizedEvent(LIFECYCLE, {"phase": "compaction_start", "compaction": report})
    completed = bool(result) and event.get("aborted") is not True
    payload: dict[str, Any] = {
        "phase": "compact_boundary" if completed else "compaction_aborted",
        "compaction": report,
        "completed": completed,
        "aborted": event.get("aborted") is True,
        "will_retry": event.get("willRetry") is True,
    }
    summary = result.get("summary")
    if completed and isinstance(summary, str) and summary:
        # What the next request carries in place of the compacted history.
        payload["summary_text"] = summary
        payload["summary_chars"] = len(summary)
    error = event.get("errorMessage")
    if isinstance(error, str) and error:
        payload["text"] = error
    return NormalizedEvent(
        LIFECYCLE, cut_by_runner(payload, summary_text=CONTEXT_TEXT_CHARS, text=500)
    )
