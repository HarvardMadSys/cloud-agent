"""Claude Code invocation and observed stream-json event normalization."""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING, Any

from cloud_agent_shared.event_payloads import parsed_cli_line, session_title_payload
from cloud_agent_shared.model_connections import anthropic_base_url
from cloud_agent_shared.runtime_catalog import CLAUDE_CODE
from cloud_agent_shared.subscriptions import CLAUDE_SUBSCRIPTION

from ..base import (
    COMPAT_ORIGIN,
    EMPTY_RUNTIME_MCP_CONFIG,
    MCP_TOKEN_ENV,
    AgentRuntime,
    ExactBaseUrl,
    MessagesBaseUrl,
    MessagesViaChatUrl,
    RuntimeCapabilities,
    RuntimeConnectionUnsupportedError,
    RuntimeMCPConfig,
    SubscriptionBaseUrl,
    compat_cli_credential,
    compat_effort_env,
    compat_launch,
    first_party,
    metered_cli_url,
)
from ..events import (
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
    cut_by_runner,
    one_of,
    reported_compaction,
    reported_context_windows,
)
from ..preview import ReplyPreview
from ..unreadable import OPTIONAL_FLAG, OPTIONAL_TEXT, unreadable, unreadable_text

if TYPE_CHECKING:
    from collections.abc import Callable

#: The first Claude Code that records a conversation's system prompt on its
#: first request and sends that record again on every resume, and with it
#: ``--system-prompt-snapshot`` (2.1.267's changelog). An earlier CLI renders
#: the prompt anew for every request, and exits on the flag as an unknown option.
PROMPT_SNAPSHOT_SINCE = (2, 1, 267)


#: How Claude Code answers a call it stopped rather than ran to an end: the
#: interrupt the owner's Stop sends, and the calls that interrupt cancels. Each
#: is an error result on the wire (2.1.353), though the call did not fail. A
#: call stopped while it ran gets the CLI's refusal text followed by a note that
#: corrects it ("this call was stopped while running, not refused"). The whole
#: result is the CLI's message to the model, not output of the call.
CANCELLED_RESULT_PREFIXES = (
    "[Request interrupted by user",
    "The user doesn't want to take this action right now.",
    "<tool_use_error>Cancelled:",
)

#: The CLI's generic refusal sentence also answers a refusal made before the call
#: ran (a hook's denial, for example), so it counts as a stop only with the note
#: the CLI appends when the call was stopped while it ran.
STOPPED_WHILE_RUNNING_PREFIX = "The user doesn't want to proceed with this tool use."
STOPPED_WHILE_RUNNING_NOTE = "this call was stopped while running, not refused"

#: How Claude Code answers an edit that would change nothing, such as an Edit
#: whose old and new strings are the same: an error result on the wire, though
#: the file is as the agent wanted it. The CLI wraps its own refusals in this
#: tag, so a command's output that only quotes the sentence does not match.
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


class ClaudeCodeRuntime(AgentRuntime):
    """Claude Code headless (``claude -p --output-format stream-json``).

    Speaks the Anthropic Messages surface to the gateway, so ``credential``
    (the job's capability token) rides in ``ANTHROPIC_API_KEY``. On an owner
    connection that offers Messages, ``credential`` is the owner's own key and
    the URL is theirs (``inference_base_url``).
    """

    name = CLAUDE_CODE.name
    binary = "claude"

    # `type: "system"` covers two unrelated things: a few genuine milestones,
    # and progress telemetry. Only these are milestones. The distinction is not
    # cosmetic — the first real job on staging stored 412 lifecycle events, 408
    # of them `subtype: "thinking_tokens"`, so a counter became 408 rows in the
    # append-only log, 408 SSE frames, and 408 ticked-off steps in the UI.
    # An allowlist rather than a denylist: a CLI upgrade that invents another
    # counter must not be able to flood the stream just because nobody had
    # heard of it yet.
    MILESTONE_SUBTYPES = frozenset({"init", "compact_boundary"})
    #: System subtypes that are understood and deliberately not stored, so they
    #: do not arrive once per job as "unclassified" and bury a subtype that
    #: really is new. Progress counters (``status``, ``thinking_tokens``,
    #: ``task_progress``), and notices whose substance is already an event: a
    #: task is a ``Bash``/``Agent`` tool call with its own result, and the
    #: driver reads ``task_*`` and ``background_tasks_changed`` straight from
    #: the stream to decide when a turn settles. Seen on the pinned 2.1.300.
    #: The one exception is a ``task_notification`` that a task ended, which
    #: is stored (:func:`_background_task_end`): a background command's result
    #: only says that it started.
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
    #: Top-level types likewise. ``tool_progress`` is a running tool's heartbeat
    #: (one every few seconds, hundreds a job), and ``keep_alive`` the CLI's own
    #: ("Liveness heartbeat ... the CLI emits it periodically", the pinned
    #: 2.1.337's SDK types); the ``control_*`` lines are the driver's own
    #: exchange with the CLI (questions, plan approval, interrupts), which it
    #: reads from the stream and records itself.
    SILENT_TYPES = frozenset(
        {
            "tool_progress",
            "keep_alive",
            "control_request",
            "control_response",
            "control_cancel_request",
        }
    )

    def __init__(self, *, clock: Callable[[], float] | None = None) -> None:
        """Track which unclassified lines this run has already reported."""
        # One adapter instance per job (see get_runtime), so this is per-run
        # state — the suppression below cannot leak across jobs.
        self._reported: set[str] = set()
        #: The CLI's own session id, captured from the ``init`` event. The
        #: retained container resumes this native locator directly; ``None``
        #: until the CLI has announced itself.
        self.session_id: str | None = None
        self._preview = ReplyPreview(clock)
        # The text block being written: ``<message id>:<block index>``.
        self._message_id: str | None = None
        self._text_block: str | None = None
        #: The synthetic user message a ``compact_boundary`` names as its
        #: summary (``preserved_segment.anchor_uuid``), until it arrives.
        self._summary_anchor: str | None = None
        #: When the main agent's current content block started streaming.
        self._block_started: float | None = None
        #: The output the main agent's current model call has reported so far.
        self._call_output = 0

    def prepare_live(
        self,
        *,
        workdir: str,
        model: str,
        model_base_url: str,
        credential: str,
        provides_isolation: bool = False,
        mcp_config: RuntimeMCPConfig = EMPTY_RUNTIME_MCP_CONFIG,
        reasoning_effort: str | None = None,
        config_dir: str | None = None,
        resume_session_id: str | None = None,
        cli_version: str | None = None,
    ) -> tuple[list[str], dict[str, str]]:
        """The resident invocation (HOT): prompts arrive on stdin, not argv.

        ``--input-format stream-json`` keeps the process alive between turns,
        reading user messages from stdin — the terminal-never-closed shape the
        design's HOT tier is. ``--replay-user-messages`` echoes each one back
        on stdout at the moment the CLI reads it into the conversation, which
        is how a message sent into a running turn is known to have landed in
        it.

        ``config_dir`` relocates the CLI's config/session storage inside the
        retained container's writable layer; ``resume_session_id`` continues
        an earlier native session after the resident process was replaced.

        ``cli_version`` is the version this member runs
        (``LaunchContext.runtime_version``). A retained chat keeps the one
        it started on after the image moves on, so a flag only later
        versions know is passed only to them.

        On the owner's own Claude subscription (``SubscriptionBaseUrl``) the
        CLI runs on the login its owner stored in ``config_dir`` with the CLI's
        own ``claude auth login``: it is given no key and no URL, and nothing
        that would outrank that login (``CLAUDE_SUBSCRIPTION.clear_env``).
        """
        del workdir, provides_isolation
        subscription = isinstance(model_base_url, SubscriptionBaseUrl)
        if subscription and not config_dir:
            # Without its member's own config dir the CLI would look for a
            # login in a HOME that is not the owner's.
            raise RuntimeConnectionUnsupportedError(
                "a turn on a Claude subscription needs its member's own config dir"
            )
        anthropic_url = "" if subscription else self.inference_base_url(model_base_url)
        translated = isinstance(model_base_url, MessagesViaChatUrl)
        argv = [
            self.binary,
            "-p",
            "--input-format",
            "stream-json",
            "--replay-user-messages",
        ]
        if resume_session_id:
            argv += ["--resume", resume_session_id]
        argv += [
            "--model",
            model,
            # Kept adjacent to --model deliberately: the resident session finds
            # the model slot by index and rebuilds the effort beside it, so the
            # two settings a turn can carry stay in one place in the argv.
            *self.effort_args(reasoning_effort),
            "--output-format",
            "stream-json",
            "--verbose",
            # Without it the CLI writes an answer only once the model has
            # finished it, so the owner watched nothing happen and then a whole
            # answer. With it the text also arrives as it is written, as
            # ``stream_event`` lines; ``_from_stream`` turns those into a
            # preview that the complete block then replaces.
            "--include-partial-messages",
            # A repository can commit .mcp.json and Claude otherwise starts
            # its stdio commands before the model's first turn. Reproduced
            # against the real CLI in this exact configuration: without this
            # flag the CLI reports the repository's own server alongside the
            # platform's, with no approval step, because the permission mode
            # below is precisely what removes the gate that would have caught
            # it. Unconditional, including for a job with no MCP servers —
            # which is where an injected one would be least expected.
            "--strict-mcp-config",
            # Fork siblings share the repository, so its project/local
            # settings are untrusted launch input. Only the member's private
            # user settings (including platform-installed hooks) are loaded.
            "--setting-sources",
            "user",
            # The driver is the session's only input. From 2.1.337 any process
            # the session starts, a repository's test script included, finds a
            # socket and token in its environment and can put a message into
            # the conversation that the model is told to act on as a
            # teammate's request; by default it is delivered. ``refuse`` opts
            # the session out; an older CLI ignores the setting
            # (tests/external/test_claude_launch_surface.py).
            "--settings",
            json.dumps({"crossSessionInbound": "refuse"}),
            # A resumed session follows this launch's instructions, as before
            # 2.1.267: by default the CLI records the system prompt, the
            # platform's appended instructions included, on the first request
            # and sends that record on every resume until a compaction, even
            # when the new launch passes other text. Within one process the
            # prompt stays the same either way, so caching is unchanged
            # (tests/external/test_claude_launch_surface.py). An earlier CLI
            # needs no flag and would exit on it. Without a known version it
            # is left out: a newer CLI then only keeps its first instructions.
            *(
                ["--system-prompt-snapshot", "off"]
                if version_at_least(cli_version, PROMPT_SNAPSHOT_SINCE)
                else []
            ),
            # The sandbox IS the boundary, so an interactive permission prompt
            # inside it has nothing left to protect — it only guarantees the
            # agent cannot do the work. Without this the CLI denies every write
            # with "you haven't granted it yet", the job produces an empty
            # patch, and (worse) a model that ignores the error still reports
            # success. Found by the first real run, not by the fake.
            "--permission-mode",
            "bypassPermissions",
            # Paired with --strict-mcp-config above: that flag makes this the
            # *only* source of MCP servers, and this supplies the platform's.
            # Passed even when empty, so the pairing has no gap.
            "--mcp-config",
            json.dumps({"mcpServers": self._mcp_endpoints(mcp_config)}),
            # AskUserQuestion and ExitPlanMode require owner interaction even in
            # bypassPermissions. The pinned CLI sends its can_use_tool request
            # over this control channel, and the live turn answers it with the
            # owner's choices.
            "--permission-prompt-tool",
            "stdio",
            # Web search is an Anthropic server tool; a Chat Completions upstream
            # behind the helper has none, and the helper refuses the request.
            *(("--disallowedTools", "WebSearch") if translated else ()),
        ]
        env = {
            "ANTHROPIC_BASE_URL": anthropic_url,
            # The SDK sends this as ``x-api-key``, which is what the check
            # authenticates with too; never ``ANTHROPIC_AUTH_TOKEN``. Behind the
            # helper it is the member's loopback token, not the provider key.
            "ANTHROPIC_API_KEY": compat_cli_credential(credential) if translated else credential,
            "MCP_TOOL_TIMEOUT": "1560000",
            # Remote MCP has a separate five-minute idle timer. The relay can
            # wait ten minutes for owner approval without sending progress;
            # keep that wait within the overall tool timeout so the CLI receives
            # the approval outcome instead of abandoning a still-pending call.
            "CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT": "1560000",
            # Referenced by the MCP config above rather than written into it,
            # so the job token never appears in a process argument.
            # The MCP relay's token, which is *not* the inference credential
            # above. Two services, two scopes, two blast radii.
            MCP_TOKEN_ENV: mcp_config.credential,
            "ANTHROPIC_MODEL": model,
            "ANTHROPIC_SMALL_FAST_MODEL": model,
            # Every subagent runs the granted model. Since 2.1.251 this names
            # only the default: an Agent call's own ``model`` and an agent
            # definition's ``model:`` outrank it unless FORCE is set too (the
            # pinned 2.1.337 sent an Agent call's ``opus`` as
            # claude-opus-5-5 without it; tests/external/test_subagent_model.py).
            "CLAUDE_CODE_SUBAGENT_MODEL": model,
            "CLAUDE_CODE_SUBAGENT_MODEL_FORCE": "1",
            # The pinned CLI retries transient inference failures inside the
            # current native turn with exponential backoff and jitter. Extend
            # its default request budget without replaying the user's prompt;
            # disabling the watchdog keeps exhaustion bounded.
            "CLAUDE_CODE_MAX_RETRIES": "15",
            "CLAUDE_CODE_RETRY_WATCHDOG": "0",
            # Telemetry and auto-update are switched off explicitly. The
            # sandbox reaches the public web, so nothing else stops the CLI
            # phoning home or replacing itself in the middle of a job.
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "DISABLE_TELEMETRY": "1",
            "DISABLE_AUTOUPDATER": "1",
        }
        if config_dir:
            # Session files land in the retained container layer instead of a
            # process-private HOME, so docker stop/start can resume them.
            env["CLAUDE_CONFIG_DIR"] = config_dir
        if subscription:
            # Every one of these outranks the stored login or moves it to
            # another host; the CLI's own small-model and subagent defaults
            # are its plan's to choose.
            for name in CLAUDE_SUBSCRIPTION.clear_env:
                env.pop(name, None)
            return argv, env
        # Behind a base URL of its own the CLI keeps what it had before 2.1.337
        # (tests/external/test_claude_context_window.py and
        # test_claude_launch_surface.py), Anthropic's own API included. On the
        # owner's own plan each of these stays the CLI's to choose.
        #
        # Compact at the 200K window the CLI assumed before 2.1.285: the pinned
        # 2.1.337 assumes 1M for a model that has it and for any id it does not
        # know, which is what a gateway serves, so a session would compact
        # only near 1M, past what most upstreams take, and then fail every turn.
        env["CLAUDE_CODE_DISABLE_1M_CONTEXT"] = "1"
        # Every tool up front: the CLI otherwise defers most of them behind a
        # tool search, which the helper refuses and a model it does not know
        # may never run. On Anthropic's own API it searched before 2.1.337 too
        # (``FIRST_PARTY_HOSTS``), with a Claude model, so it still does there.
        if not first_party(CLAUDE_CODE.name, anthropic_url):
            env["ENABLE_TOOL_SEARCH"] = "false"
        # Its task list (TaskCreate, TaskUpdate, ...) on every model, as
        # before 2.1.268, which offers it only to older Claude models: the
        # chat's activity overview reads that list.
        env["CLAUDE_CODE_ENABLE_TODO_TOOLS"] = "1"
        if isinstance(model_base_url, MessagesViaChatUrl):
            # The model is pinned later through ``--model``; the helper locks to it.
            return compat_launch(
                argv,
                env,
                model_base_url,
                credential,
                model=model,
                reasoning_effort=reasoning_effort,
            )
        return argv, env

    @staticmethod
    def inference_base_url(model_base_url: str) -> str:
        """``ANTHROPIC_BASE_URL``: the Gateway relay's, or an owner connection's.

        The SDK appends ``/v1/messages``, so both drop one trailing ``/v1``.
        A connection's path is otherwise kept exactly (a gateway's
        ``/anthropic`` prefix stays), and only a Messages connection is
        accepted: the control plane refuses any other pairing, and this is
        the last stop before a key reached a protocol it is not for.
        """
        if isinstance(model_base_url, MessagesBaseUrl):
            url = anthropic_base_url(str(model_base_url))
            return metered_cli_url(url) if model_base_url.metered else url
        if isinstance(model_base_url, MessagesViaChatUrl):
            # The member's compatibility helper, at the origin its launcher binds.
            return COMPAT_ORIGIN
        if isinstance(model_base_url, ExactBaseUrl):
            raise RuntimeConnectionUnsupportedError(
                "Claude Code speaks Anthropic Messages, which this connection does not offer"
            )
        return model_base_url.rstrip("/").removesuffix("/v1")

    @staticmethod
    def user_message_line(text: str) -> str:
        """One stdin line carrying one user turn, in the CLI's wire shape."""
        return json.dumps(
            {
                "type": "user",
                "message": {"role": "user", "content": [{"type": "text", "text": text}]},
            }
        )

    @staticmethod
    def turn_settled(line: str) -> bool:
        """Whether this stdout line is the CLI's end-of-turn result event."""
        try:
            event = parsed_cli_line(line)
        except json.JSONDecodeError:
            return False
        return isinstance(event, dict) and event.get("type") == "result"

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

        Not discarded outright, so a line nobody has classified yet is still
        discoverable in the event log. Repeats are dropped: an unclassified
        counter or heartbeat would otherwise be stored once per emission, which
        is what once turned 408 ``thinking_tokens`` lines into 408 rows.
        """
        if reason in self._reported:
            return None
        self._reported.add(reason)
        return self._raw(line, reason)

    def _from_system(self, line: str, event: dict[str, Any]) -> NormalizedEvent | None:
        """A ``type: "system"`` line: a milestone, a retry notice, or telemetry."""
        subtype = str(event.get("subtype") or "system").strip() or "system"
        if subtype == "api_retry":
            # Each notice describes a new request attempt and its wait;
            # suppressing repeated subtypes would hide the retry progress.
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
            # The session's name: one its owner gave with ``/rename`` in a
            # prompt, or the one a resumed session already had, which the CLI
            # reports again when a new process resumes it. A first turn's
            # prompt starts with the platform's notes, so the CLI runs
            # ``/rename`` only from the second turn on. The CLI writes a title
            # of its own accord only for an Agent SDK host that allows
            # nonessential traffic, and never reports it here; this launch is
            # not such a host and turns that traffic off.
            named = session_title_payload(event.get("title"))
            return NormalizedEvent(LIFECYCLE, named) if named else None
        if subtype in self.SILENT_SUBTYPES:
            return None
        if subtype not in self.MILESTONE_SUBTYPES:
            return self._report_once(line, f"unclassified system subtype {subtype!r}")
        # Only the session's own init is republished as its inventory. A
        # subagent emits the same subtype for a narrower menu, and the
        # normalized event carries no marker saying which one it was, so
        # attaching the inventory there would read as the session's.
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
        """Preview the answer text the model is writing.

        Only answer text is previewed. Thinking stays a single status in the
        chat, and a tool call's input is shown once it is complete; a file the
        model writes would otherwise arrive as thousands of fragments. A
        subagent's text is not the conversation's answer, so it is left out
        too. Every other line is consumed here and stored nowhere, which is
        safe because the CLI repeats the complete content in ``assistant`` lines,
        except a model call's output count (see :meth:`_call_usage`).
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
            return None
        if kind == "message_delta":
            return self._call_usage(stream)
        if kind == "content_block_start":
            # When the block began streaming, for its duration (``block_ms``).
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

        The ``assistant`` lines repeat the usage the call reported as it began,
        when it had written nothing: its output is ``0`` (``1`` from Anthropic)
        however long it runs. The real count arrives in the call's
        ``message_delta`` lines, after its blocks; the count is cumulative and
        a call may send more than one, so each rise is reported. Under the
        same ``usage_id`` as those blocks, it raises that call's output in the
        running thread stats (which keep each call's largest count) as soon as
        it is known, rather than when the turn's ``result`` reports the total.
        Only the output count: a gateway's delta may also restate the input,
        and the stats keep the larger of the estimate and the exact value.

        A subagent's calls are not counted here: the CLI does not forward a
        subagent's stream, and its ``assistant`` lines carry only the
        start-of-call usage too, so its output arrives with the turn's
        ``result``.
        """
        usage = stream.get("usage")
        output = usage.get("output_tokens") if isinstance(usage, dict) else None
        if self._message_id is None or type(output) is not int or output <= self._call_output:
            return None
        self._call_output = output
        return NormalizedEvent(
            USAGE, {"usage": {"output_tokens": output}, "usage_id": self._message_id}
        )

    def _from_assistant(self, line: str, event: dict[str, Any]) -> NormalizedEvent:
        """Map an assistant turn to its most significant block."""
        message = event.get("message") or {}
        blocks = (message.get("content") or []) if isinstance(message, dict) else None
        if not isinstance(blocks, list):
            return self._raw(line, "assistant message without content blocks")
        usage = message.get("usage") or {}
        # The CLI emits text and parallel tools as separate blocks of one
        # response, each repeating its usage. Keep the identity for counting.
        usage_fields = {"usage": usage or None, "usage_id": message.get("id")}
        parent_tool_use_id = event.get("parent_tool_use_id")
        if isinstance(parent_tool_use_id, str) and parent_tool_use_id:
            # The enclosing Task/Agent call owns these blocks. Keep that
            # recorded relationship so the UI can distinguish a child agent's
            # activity and reply from the conversation's own answer.
            usage_fields["parent_tool_use_id"] = parent_tool_use_id
        elif self._block_started is not None:
            # Claude Code (2.1.220, 2.1.337) writes a block's complete line as the block
            # ends: the time since its start is how long it streamed to this
            # host. Passive (no request of its own), one number per block.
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
            # Claude Code (2.1.220, 2.1.337) writes a block's complete line before that
            # block's stop event, so this is the block that was previewed.
            payload["preview_id"] = preview_id
            self._preview.finish(preview_id)
            self._text_block = None
        return NormalizedEvent(MESSAGE, payload)

    def _from_user(self, event: dict[str, Any]) -> NormalizedEvent | None:
        """Map a tool result echoed back into the conversation."""
        if event.get("isReplay"):
            # A user message the CLI read from stdin, echoed back: the driver
            # accounts for it, and it is nothing new to report.
            return None
        summary = self._compaction_summary(event)
        if summary is not None:
            return summary
        content = _record_content(event)
        blocks = content if isinstance(content, (str, list)) else []
        parent_tool_use_id = event.get("parent_tool_use_id")
        parent_fields = (
            {"parent_tool_use_id": parent_tool_use_id}
            if isinstance(parent_tool_use_id, str) and parent_tool_use_id
            else {}
        )
        # Native tools carry their structured result outside the content block.
        # TaskCreate's assigned task ID is here rather than in its input.
        structured_output = event.get("tool_use_result")
        result_fields = (
            {"structured_output": structured_output}
            if isinstance(structured_output, (dict, list))
            else {}
        )
        for block in blocks:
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
        injected = _record_content_text(blocks)
        if injected.strip():
            # Not the owner's message (those come back as replays) and not a
            # tool result: text the CLI itself added to the conversation, such
            # as a skill's body or an interrupt marker. Kept, bounded, as an
            # injection the Context view lists.
            flags = [name for name in ("isSynthetic", "isMeta") if event.get(name)]
            return NormalizedEvent(
                LIFECYCLE,
                cut_by_runner(
                    {
                        "phase": "context_injection",
                        "source": "claude_user_line",
                        "label": ",".join(flags) or "user_line",
                        "text": injected,
                        "chars": len(injected),
                        **({"truncated": True} if len(injected) > SUMMARY_TEXT_CHARS else {}),
                        **parent_fields,
                    },
                    text=SUMMARY_TEXT_CHARS,
                ),
            )
        return NormalizedEvent(RAW, {"text": "user turn without a tool result"})

    def _compaction_summary(self, event: dict[str, Any]) -> NormalizedEvent | None:
        """The summary a compaction carries forward, from the message it names.

        After ``compact_boundary`` Claude Code 2.1.220 writes the summary as a
        synthetic user message whose uuid is the boundary's anchor. It is what
        the next request carries in place of the compacted history.
        """
        anchor = self._summary_anchor
        if not anchor or event.get("uuid") != anchor or not event.get("isSynthetic"):
            return None
        self._summary_anchor = None
        text = _record_content_text(_record_content(event))
        return NormalizedEvent(
            LIFECYCLE,
            cut_by_runner(
                {
                    "phase": "compaction_summary",
                    "text": text,
                    "chars": len(text),
                    **({"truncated": True} if len(text) > SUMMARY_TEXT_CHARS else {}),
                },
                text=SUMMARY_TEXT_CHARS,
            ),
        )

    def _from_result(self, event: dict[str, Any]) -> NormalizedEvent:
        """Map the terminal result line."""
        # Result usage is the total for this query (one platform attempt),
        # including failed queries. It supersedes provisional block usage.
        usage_fields = {"usage": event.get("usage") or None, "usage_scope": "attempt"}
        # An outcome that cannot be read may have been an error.
        problem = unreadable(event, "is_error", *OPTIONAL_FLAG) or unreadable(
            event, "terminal_reason", *OPTIONAL_TEXT
        )
        if problem or event.get("is_error") or event.get("terminal_reason") == "api_error":
            # An API failure arrives as subtype "success" with the reason in
            # ``result``; the error subtypes carry it in ``errors`` instead
            # (both verified against 2.1.220).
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
                        **_context_window_fields(event),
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
                # Reported for observability only. The billing authority is
                # api_logs.agent_job_id — the platform never trusts a number
                # the agent computed about itself.
                "reported_cost_usd": event.get("total_cost_usd"),
                **_context_window_fields(event),
            },
        )

    #: Captured from the CLI's requests (2.1.220, and the pinned 2.1.337 by
    #: tests/external/test_effort_wire_cli.py), **not** from ``--help``: the 2.1.90
    #: help string reads "(low, medium, high, max)" and this list was first
    #: written from it, missing ``xhigh`` — which the CLI does put on the wire.
    #: Reading the documentation instead of the request is how a level the
    #: product supports went unoffered.
    #:
    #: Exactness matters more here than for the config-file runtimes, because
    #: **an unrecognised level is not refused, it silently becomes ``high``**
    #: (``--effort ultra``, ``none`` and ``minimal`` all arrive as ``high``).
    #: A level declared here that the CLI does not know would therefore run at
    #: a depth nobody chose while reporting the one they did.
    EFFORT_LEVELS = CLAUDE_CODE.reasoning_efforts

    @staticmethod
    def bind_live_env(
        env: dict[str, str], *, model: str, reasoning_effort: str | None
    ) -> dict[str, str]:
        """The resident launch template's environment, bound to its first turn.

        The template is built with ``model=""`` and at Auto. Delegated requests
        are bound to the residency's model too, and behind the compatibility
        helper -- which never forwards the CLI's own effort field -- the helper
        is told the turn's level (``compat_effort_env``).
        """
        bound = {
            **env,
            "ANTHROPIC_MODEL": model,
            "ANTHROPIC_SMALL_FAST_MODEL": model,
            "CLAUDE_CODE_SUBAGENT_MODEL": model,
        }
        return compat_effort_env(bound, reasoning_effort)

    def effort_args(self, effort: str | None) -> list[str]:
        """Express effort as ``--effort <level>``."""
        if self._check_effort(effort) is None:
            return []
        return ["--effort", str(effort)]

    def capabilities(self) -> RuntimeCapabilities:
        """Claude Code takes the platform's MCP relay and an effort level."""
        return RuntimeCapabilities(mcp=CLAUDE_CODE.mcp, reasoning_efforts=self.EFFORT_LEVELS)


def _compaction_fields(subtype: str, event: dict[str, Any]) -> dict[str, Any]:
    """A ``compact_boundary``'s own account of the compaction.

    Claude Code 2.1.220 sends ``compact_metadata`` with the trigger (``auto`` or
    ``manual``), the tokens before, and from later releases the tokens after.
    Stored so a reader can show what the CLI said it reclaimed rather than
    guess it from the next request's size.
    """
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


#: How Claude Code says a background task ended, in a ``task_notification``
#: and in the notice it reads into the conversation (2.1.3xx).
BACKGROUND_TASK_END_STATUSES = frozenset({"completed", "failed", "stopped", "killed"})
#: Characters kept of a task's or a call's id; Claude Code's are far shorter.
BACKGROUND_TASK_ID_CHARS = 128


def _background_task_end(event: dict[str, Any]) -> NormalizedEvent | None:
    """A background task's end, which nothing else the platform stores records.

    A command run in the background (``Bash`` with ``run_in_background``, or
    one its timeout moved there) has a result that only says it started, with
    its task id (``backgroundTaskId``). Claude reads the notice that it ended
    into the conversation as a replayed message, which is not stored either.
    This record is the one that says the task ended, so the web app can tell a
    command still in the background from one that finished during the turn.

    Only the ids and the status are kept: the summary repeats the command, and
    the output file is in the call's own result. A notice with no end status
    (a Monitor's event) and a subagent's own notice stay silent, as before.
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


def _context_window_fields(event: dict[str, Any]) -> dict[str, Any]:
    """The context window each model of this query ran under, when reported."""
    windows = reported_context_windows(event.get("modelUsage"))
    return {"context_windows": windows} if windows else {}


#: Characters of a compaction summary kept on its event.
SUMMARY_TEXT_CHARS = 4000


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

    ``cancelled`` when it says the call was stopped, which the web app then
    reads as it reads Codex's interrupted items; ``skipped`` when it says an
    edit had nothing to change, which the web app shows in grey as Skipped.
    The host counts neither among a turn's failed tool calls.
    """
    if not is_error:
        return {}
    text = _record_content_text(content).lstrip()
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


def _record_content_text(content: Any) -> str:
    """A message's text, whether the CLI sent a string or text blocks."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(block.get("text") or "")
            for block in content
            if isinstance(block, dict) and block.get("type") == "text"
        )
    return ""
