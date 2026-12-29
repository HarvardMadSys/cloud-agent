"""Unit tests for agent runtime adapters."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from tests.support.model_urls import connection_url

from cloud_agent.context.context_profile import ContextProfileAccumulator
from cloud_agent.domain.thread_stats import AttemptStatsAccumulator
from cloud_agent_host.runtimes import (
    MAX_INIT_TOOLS,
    MERGED_MCP_SERVER_NAME,
    REPLY_PREVIEW,
    AgentRuntime,
    ClaudeCodeRuntime,
    CodexRuntime,
    ExactBaseUrl,
    KiloRuntime,
    MessagesBaseUrl,
    NormalizedEvent,
    OpencodeRuntime,
    PiRuntime,
    ReplyPreview,
    RuntimeEffortUnsupportedError,
    RuntimeMCPConfig,
    RuntimeMCPUnavailableError,
    cut_once_masked,
)
from cloud_agent_host.runtimes.codex.adapter import NATIVE_LAUNCHER
from cloud_agent_shared.event_payloads import (
    MAX_EVENT_PAYLOAD_BYTES,
    MAX_SESSION_TITLE_CHARS,
    TRUNCATION_NOTICE,
)
from cloud_agent_shared.protocol_compat.messages_chat import OpenAIToAnthropicStreamTranslator
from cloud_agent_shared.runtime_catalog import (
    RuntimeDefinition,
    runtime_reasoning_efforts,
    runtimes_supporting_mcp,
)
from cloud_agent_shared.secret_redaction import SecretRedactor

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "agent_runtime_streams"


def _contract_lines() -> list[str]:
    """Return the synthetic Claude Code contract stream, line by line."""
    return (_FIXTURES / "claude_code_stream_contract.jsonl").read_text().splitlines()


def test_synthetic_contract_stream_maps_to_the_normalized_kinds():
    """The sanitized contract stream preserves the six observed event kinds."""
    runtime = ClaudeCodeRuntime()
    events = [event for line in _contract_lines() if (event := runtime.parse_event(line))]
    kinds = [event.event_type for event in events]
    # init -> tool_use -> rate-limit notice -> tool_result -> answer -> result
    assert kinds == [
        "lifecycle",
        "tool_use",
        "lifecycle",
        "tool_result",
        "message",
        "lifecycle",
    ]
    assert "raw" not in kinds, "synthetic contract stream should be fully recognized"
    # The init carries the harness fields the CLI was observed to emit.
    init = events[0]
    assert init.payload["phase"] == "init"
    assert init.payload["harness"]["tools"] == ["bash", "read"]
    assert init.payload["harness"]["permission_mode"] == "default"
    result = events[-1]
    assert result.payload["phase"] == "result"
    assert "PWD_OK" in result.payload["text"]
    # The runtime's self-reported cost is present for observability, labelled
    # as reported; api_logs remains the billing authority.
    assert result.payload["reported_cost_usd"] is not None


@pytest.mark.parametrize("content_blocks", [False, True])
def test_claude_task_create_preserves_the_assigned_id_in_structured_output(content_blocks):
    """A native result links a task's recorded name to subsequent ID updates."""
    runtime = ClaudeCodeRuntime()
    input_fields = {"subject": "Build", "description": "Build the notification helper."}
    tool_use = runtime.parse_event(
        json.dumps(
            {
                "type": "assistant",
                "message": {
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "create-call",
                            "name": "TaskCreate",
                            "input": input_fields,
                        }
                    ]
                },
            }
        )
    )
    acknowledgement = "Task #1 created successfully: Build"
    content = [{"type": "text", "text": acknowledgement}] if content_blocks else acknowledgement
    structured_output = {"task": {"id": "1", "subject": "Build"}}
    result = runtime.parse_event(
        json.dumps(
            {
                "type": "user",
                "message": {
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": "create-call",
                            "content": content,
                        }
                    ]
                },
                "tool_use_result": structured_output,
            }
        )
    )

    assert tool_use.payload["input"] == input_fields
    assert result.event_type == "tool_result"
    assert result.payload == {
        "tool_use_id": tool_use.payload["id"],
        "is_error": False,
        "content": json.dumps(content) if content_blocks else acknowledgement,
        "structured_output": structured_output,
    }


@pytest.mark.parametrize("metadata", [None, "not structured"])
def test_claude_tool_result_omits_unstructured_metadata(metadata):
    """Malformed optional result metadata never replaces the native content."""
    event = ClaudeCodeRuntime().parse_event(
        json.dumps(
            {
                "type": "user",
                "message": {
                    "content": [
                        {"type": "tool_result", "tool_use_id": "call", "content": "Tool output"}
                    ]
                },
                "tool_use_result": metadata,
            }
        )
    )
    assert event.payload == {"tool_use_id": "call", "is_error": False, "content": "Tool output"}


def _claude_tool_result(*, is_error: bool, content: object) -> NormalizedEvent | None:
    """A Claude Code tool result line, as the adapter reads it."""
    block = {"type": "tool_result", "tool_use_id": "call", "is_error": is_error, "content": content}
    return ClaudeCodeRuntime().parse_event(
        json.dumps({"type": "user", "message": {"content": [block]}})
    )


@pytest.mark.parametrize(
    "content",
    [
        # What the owner's Stop leaves on a running call (2.1.353), as text or blocks.
        "[Request interrupted by user for tool use]",
        [{"type": "text", "text": "[Request interrupted by user for tool use]"}],
        "The user doesn't want to take this action right now. STOP what you are doing and "
        "wait for the user to tell you how to proceed.",
        # A call the Stop caught while it ran: the refusal text and the CLI's correction.
        "The user doesn't want to proceed with this tool use. The tool use was rejected (eg. "
        "if it was a file edit, the new_string was NOT written to the file). STOP what you are "
        "doing and wait for the user to tell you how to proceed. Correction to the text above: "
        "this call was stopped while running, not refused before it ran.",
        "<tool_use_error>Cancelled: Claude ended the conversation</tool_use_error>",
    ],
)
def test_claude_marks_a_call_it_stopped_as_cancelled_not_failed(content):
    """The CLI answers a stopped call with an error result; the call itself did not fail."""
    event = _claude_tool_result(is_error=True, content=content)

    assert event is not None
    assert event.payload["is_error"] is True
    assert event.payload["native_tool_status"] == "cancelled"


@pytest.mark.parametrize(
    "content",
    [
        "<tool_use_error>No changes to make: old_string and new_string are exactly the same."
        "</tool_use_error>",
        [
            {
                "type": "text",
                "text": "\n<tool_use_error>No changes to make: old_string and new_string are "
                "exactly the same.</tool_use_error>",
            }
        ],
    ],
)
def test_claude_marks_an_edit_with_nothing_to_change_as_skipped_not_failed(content):
    """The CLI refuses an edit that changes nothing with an error result; the file is as asked."""
    event = _claude_tool_result(is_error=True, content=content)

    assert event is not None
    assert event.payload["is_error"] is True
    assert event.payload["native_tool_status"] == "skipped"


@pytest.mark.parametrize(
    ("is_error", "content"),
    [
        (True, "Exit code 1\nnpm ERR! missing script: test"),
        # Output that only quotes the marker is the call's output, not a stop.
        (False, "[Request interrupted by user for tool use]"),
        (True, "grep found: [Request interrupted by user for tool use]"),
        # A command that prints the no-change sentence is not the CLI's refusal.
        (True, "No changes to make: old_string and new_string are exactly the same."),
        (False, "<tool_use_error>No changes to make: nothing</tool_use_error>"),
        # The CLI's refusal sentence alone, as a hook's denial or a refused permission
        # prompt leaves it: the call was refused before it ran, not stopped.
        (
            True,
            "The user doesn't want to proceed with this tool use. The tool use was rejected "
            "(eg. if it was a file edit, the new_string was NOT written to the file). STOP what "
            "you are doing and wait for the user to tell you how to proceed.",
        ),
    ],
)
def test_claude_leaves_failures_and_outputs_as_they_are(is_error, content):
    """Only an error result that begins with the CLI's own marker is a cancellation or a skip."""
    event = _claude_tool_result(is_error=is_error, content=content)

    assert event is not None
    assert "native_tool_status" not in event.payload


def test_claude_replayed_user_message_does_not_republish_structured_output():
    """Native stdin echoes remain ignored even when they contain result data."""
    event = ClaudeCodeRuntime().parse_event(
        json.dumps(
            {
                "type": "user",
                "isReplay": True,
                "message": {
                    "content": [
                        {"type": "tool_result", "tool_use_id": "call", "content": "Tool output"}
                    ]
                },
                "tool_use_result": {"task": {"id": "1", "subject": "Build"}},
            }
        )
    )
    assert event is None


def test_unrecognized_lines_become_raw_not_dropped():
    """A format change degrades to a log tail instead of silence."""
    runtime = ClaudeCodeRuntime()
    for line in ('{"type":"brand_new_thing","x":1}', "not json at all", "[1,2,3]"):
        event = runtime.parse_event(line)
        assert event is not None
        assert event.event_type == "raw"
        assert event.payload["text"]
    # Empty output produces no event at all.
    assert runtime.parse_event("   ") is None


@pytest.mark.parametrize(
    ("result", "text"),
    [
        # An API failure: the reason is the result text (staging, 2026-09-27).
        (
            {
                "subtype": "success",
                "api_error_status": 403,
                "result": "Failed to authenticate. API Error: 403 This account has no active API key",
            },
            "Failed to authenticate. API Error: 403 This account has no active API key",
        ),
        # The error subtypes carry it in ``errors`` (the pinned 2.1.220).
        (
            {"subtype": "error_max_turns", "errors": ["Reached maximum number of turns (8)"]},
            "Reached maximum number of turns (8)",
        ),
        ({"subtype": "error_during_execution", "errors": []}, "error_during_execution"),
    ],
)
def test_a_claude_error_result_says_why(result, text):
    event = ClaudeCodeRuntime().parse_event(
        json.dumps({"type": "result", "is_error": True, **result})
    )
    assert event.event_type == "error"
    assert event.payload["text"] == text


@pytest.mark.parametrize("is_error", [False])
def test_terminal_api_failure_overrides_the_success_subtype(is_error):
    failure = {
        "type": "result",
        "subtype": "success",
        "terminal_reason": "api_error",
        "api_error_status": 503,
        "result": "API Error: 503 No provider is currently available for model 'kimi-k3'.",
        "usage": {"input_tokens": 5},
    }
    if is_error is not None:
        failure["is_error"] = is_error
    event = ClaudeCodeRuntime().parse_event(json.dumps(failure))
    assert event.event_type == "error"
    assert event.payload["terminal_reason"] == "api_error"
    assert event.payload["api_error_status"] == 503
    assert event.payload["text"] == failure["result"]
    assert event.payload["usage"] == {"input_tokens": 5}
    assert event.payload["usage_scope"] == "attempt"


def test_successful_terminal_reason_remains_a_result():
    event = ClaudeCodeRuntime().parse_event(
        json.dumps({"type": "result", "subtype": "success", "terminal_reason": "end_turn"})
    )
    assert event.event_type == "lifecycle"
    assert event.payload["phase"] == "result"


@pytest.mark.parametrize("is_error", [None])
def test_terminal_api_failure_uses_errors_when_result_is_absent(is_error):
    failure = {
        "type": "result",
        "subtype": "success",
        "terminal_reason": "api_error",
        "api_error_status": 503,
        "errors": ["No provider is currently available"],
    }
    if is_error is not None:
        failure["is_error"] = is_error
    event = ClaudeCodeRuntime().parse_event(json.dumps(failure))

    assert event.event_type == "error"
    assert event.payload["text"] == "No provider is currently available"
    assert event.payload["terminal_reason"] == "api_error"
    assert event.payload["api_error_status"] == 503


def test_api_retry_notices_report_each_attempt_and_delay():
    runtime = ClaudeCodeRuntime()
    for attempt, delay_ms in [(1, 5000), (2, 10000)]:
        event = runtime.parse_event(
            json.dumps(
                {
                    "type": "system",
                    "subtype": "api_retry",
                    "attempt": attempt,
                    "max_retries": 10,
                    "retry_delay_ms": delay_ms,
                    "error_status": 503,
                }
            )
        )
        assert event.event_type == "lifecycle"
        assert event.payload == {
            "phase": "api_retry",
            "attempt": attempt,
            "max_retries": 10,
            "retry_delay_ms": delay_ms,
            "error_status": 503,
        }


@pytest.mark.parametrize("kind", ["text", "tool_result"])
def test_claude_transcript_preserves_content_past_4000_characters(kind):
    """A long answer or tool result must survive normalization in full."""
    content = "repository detail\n" * 500 + "END OF CONTENT"
    if kind == "result":
        raw = {"type": "result", "result": content}
        key = "text"
    elif kind == "tool_result":
        raw = {
            "type": "user",
            "message": {"content": [{"type": kind, "content": content}]},
        }
        key = "content"
    else:
        raw = {
            "type": "assistant",
            "message": {"content": [{"type": kind, kind: content}]},
        }
        key = "text"
    event = ClaudeCodeRuntime().parse_event(json.dumps(raw))
    assert event.payload[key] == content


@pytest.mark.parametrize("kind", ["text", "tool_use"])
def test_claude_subagent_blocks_keep_the_parent_call_identity(kind):
    """Child activity retains its recorded owner without changing native ids."""
    block = {"type": kind, kind: "Child reply"}
    if kind == "tool_use":
        block = {"type": kind, "id": "child-tool", "name": "Read", "input": {"path": "a.py"}}
    event = ClaudeCodeRuntime().parse_event(
        json.dumps(
            {
                "type": "assistant",
                "parent_tool_use_id": "parent-agent-call",
                "message": {
                    "id": "child-message",
                    "content": [block],
                    "usage": {"input_tokens": 3},
                },
            }
        )
    )
    assert event.payload["parent_tool_use_id"] == "parent-agent-call"
    assert event.payload["usage_id"] == "child-message"
    assert event.payload["usage"] == {"input_tokens": 3}
    if kind == "tool_use":
        assert event.payload["id"] == "child-tool"
        assert event.payload["input"] == {"path": "a.py"}
    else:
        assert event.payload["text"] == "Child reply"
        assert "preview_id" not in event.payload


def test_claude_subagent_tool_result_keeps_the_parent_call_identity():
    """Results remain paired to the child tool and attributable to its agent."""
    event = ClaudeCodeRuntime().parse_event(
        json.dumps(
            {
                "type": "user",
                "parent_tool_use_id": "parent-agent-call",
                "message": {
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": "child-tool",
                            "content": "Child tool output",
                            "is_error": True,
                        }
                    ]
                },
            }
        )
    )
    assert event.payload == {
        "tool_use_id": "child-tool",
        "is_error": True,
        "content": "Child tool output",
        "parent_tool_use_id": "parent-agent-call",
    }


@pytest.mark.parametrize("parent", ["", {"id": "untrusted"}])
@pytest.mark.parametrize("kind", ["assistant", "user"])
def test_claude_does_not_invent_a_parent_call_identity(parent, kind):
    """Only a nonempty recorded string identifies a parent agent call."""
    block = (
        {"type": "tool_use", "id": "t", "name": "Read", "input": {}}
        if kind == "assistant"
        else {"type": "tool_result", "tool_use_id": "t", "content": "ok"}
    )
    event = ClaudeCodeRuntime().parse_event(
        json.dumps({"type": kind, "parent_tool_use_id": parent, "message": {"content": [block]}})
    )
    assert "parent_tool_use_id" not in event.payload


def _partial_stream_lines() -> list[str]:
    """The pinned 2.1.220 with ``--include-partial-messages``, sanitized."""
    return (_FIXTURES / "claude_code_partial_stream_contract.jsonl").read_text().splitlines()


class _Clock:
    """A monotonic clock that moves only when read, by ``step``."""

    def __init__(self, step: float = 0.0) -> None:
        self.now = 0.0
        self.step = step

    def __call__(self) -> float:
        self.now += self.step
        return self.now


def _pieces(events) -> list[tuple[str, str]]:
    return [
        (event.payload["preview_id"], event.payload["delta"])
        for event in events
        if event.event_type == "raw" and event.payload.get("protocol") == REPLY_PREVIEW
    ]


def test_a_preview_reports_the_first_piece_at_once_and_then_batches():
    clock = _Clock()
    preview = ReplyPreview(clock)
    assert preview.add("a", "Hel") == {"protocol": REPLY_PREVIEW, "preview_id": "a", "delta": "Hel"}
    clock.now = 0.1
    assert preview.add("a", "lo ") is None
    clock.now = 0.2
    assert preview.add("a", "there")["delta"] == "lo there"
    # Each answer has its own interval; another one starts at once.
    assert preview.add("b", "x")["delta"] == "x"
    assert preview.add("a", "!") is None
    # Text that is complete goes out without waiting.
    assert preview.flush("a")["delta"] == "!"
    assert preview.flush("a") is None


def test_a_preview_follows_a_harness_that_resends_the_whole_text():
    preview = ReplyPreview(_Clock(step=1.0))
    assert preview.grow_to("p", "Hello")["delta"] == "Hello"
    assert preview.grow_to("p", "Hello world")["delta"] == " world"
    assert preview.grow_to("p", "Hello world") is None
    # Rewritten instead of extended: the preview starts again from the new text.
    reset = preview.grow_to("p", "Goodbye")
    assert reset == {
        "protocol": REPLY_PREVIEW,
        "preview_id": "p",
        "delta": "Goodbye",
        "reset": True,
    }
    preview.finish("p")
    assert preview.grow_to("p", "Goodbye now")["delta"] == "Goodbye now"


def test_claude_previews_the_answer_text_and_nothing_else():
    """Only the answer streams; the complete blocks arrive as before and name it."""
    runtime = ClaudeCodeRuntime(clock=_Clock(step=1.0))
    events = [
        event
        for line in _partial_stream_lines()
        if (event := runtime.parse_event(line)) is not None
    ]
    assert _pieces(events) == [
        ("msg_1:1", "Let me "),
        ("msg_1:1", "look at "),
        ("msg_1:1", "the workspace."),
        ("msg_2:0", "The "),
        ("msg_2:0", "workspace "),
        ("msg_2:0", "is "),
        ("msg_2:0", "here. "),
        ("msg_2:0", "Done."),
    ]
    # A piece carries no usage or ``usage_id`` for accounting to count.
    for event in events:
        if event.event_type == "raw":
            assert set(event.payload) == {"protocol", "preview_id", "delta"}
    # Thinking, a tool call's input and the message frame are consumed, not
    # stored: the normalized transcript is the one the CLI gave without the flag,
    # plus one usage event per model call, carrying the output count only its
    # message_delta reports.
    assert [event.event_type for event in events if event.event_type != "raw"] == [
        "thinking",
        "message",
        "tool_use",
        "usage",
        "tool_result",
        "message",
        "usage",
        "lifecycle",
    ]
    messages = [event.payload for event in events if event.event_type == "message"]
    assert [(m["text"], m["preview_id"], m["usage_id"]) for m in messages] == [
        ("Let me look at the workspace.", "msg_1:1", "msg_1"),
        ("The workspace is here. Done.", "msg_2:0", "msg_2"),
    ]

    # The running stats see a call's real output once it ends, not at the
    # result. Claude's ``assistant`` lines repeat the usage a call reported as it
    # began (output ``1`` here, ``0`` through the gateway), so while a turn ran
    # its output read as nothing. Each call's ``message_delta`` carries the count.
    usage = [e.payload for e in events if e.event_type == "usage"]
    assert usage == [
        {"usage": {"output_tokens": 9}, "usage_id": "msg_1"},
        {"usage": {"output_tokens": 5}, "usage_id": "msg_2"},
    ]
    blocks = [e.payload for e in events if e.event_type in {"thinking", "message", "tool_use"}]
    assert {b["usage_id"] for b in blocks} == {"msg_1", "msg_2"}, "same ids as the blocks"
    result = next(e for e in events if e.payload.get("usage_scope") == "attempt")
    assert (
        sum(u["usage"]["output_tokens"] for u in usage) == result.payload["usage"]["output_tokens"]
    )
    before_result = AttemptStatsAccumulator(attempt_id=1, job_id="ajob_1")
    before_result.extend(
        {"event_type": e.event_type, "payload": e.payload, "seq": seq}
        for seq, e in enumerate(events, start=1)
        if e.payload.get("usage_scope") != "attempt"
    )
    assert before_result.finish().output_tokens == 14


def test_claude_batches_pieces_and_drops_the_rest_at_the_complete_block():
    runtime = ClaudeCodeRuntime(clock=_Clock(step=0.0))
    events = [
        event
        for line in _partial_stream_lines()
        if (event := runtime.parse_event(line)) is not None
    ]
    # With the clock standing still only the first piece of each block is due;
    # the complete message carries the rest.
    assert _pieces(events) == [("msg_1:1", "Let me "), ("msg_2:0", "The ")]


def test_a_claude_subagents_text_is_not_previewed():
    """A subagent's answer is reported by its complete lines only."""
    runtime = ClaudeCodeRuntime(clock=_Clock(step=1.0))
    for line in _partial_stream_lines():
        record = json.loads(line)
        if record["type"] == "stream_event":
            record["parent_tool_use_id"] = "toolu_task"
            assert runtime.parse_event(json.dumps(record)) is None


def test_a_call_reporting_its_output_twice_counts_the_later_total():
    """``message_delta`` counts are cumulative; a call may send more than one."""
    runtime = ClaudeCodeRuntime()

    def stream(event):
        return runtime.parse_event(json.dumps({"type": "stream_event", "event": event}))

    # A delta with no call started adds nothing.
    assert stream({"type": "message_delta", "usage": {"output_tokens": 9}}) is None
    start = {"type": "message_start", "message": {"id": "msg_1", "usage": {"output_tokens": 1}}}
    assert stream(start) is None
    reported = [
        event.payload
        for count in (2, 9, 9, 4)
        if (event := stream({"type": "message_delta", "usage": {"output_tokens": count}}))
    ]
    assert reported == [
        {"usage": {"output_tokens": 2}, "usage_id": "msg_1"},
        {"usage": {"output_tokens": 9}, "usage_id": "msg_1"},
    ]
    rollup = AttemptStatsAccumulator(attempt_id=1, job_id="ajob_1")
    rollup.extend(
        {"event_type": "usage", "payload": payload, "seq": seq}
        for seq, payload in enumerate(reported, start=1)
    )
    assert rollup.finish().output_tokens == 9


def _claude_call_usage(start: dict[str, Any], *deltas: dict[str, Any]) -> list[dict[str, Any]]:
    """The payloads of the ``usage`` events one streamed call gives."""
    runtime = ClaudeCodeRuntime()
    stream = [
        {"type": "message_start", "message": {"id": "msg_1", "usage": start}},
        *({"type": "message_delta", "usage": usage} for usage in deltas),
    ]
    events = [
        runtime.parse_event(json.dumps({"type": "stream_event", "event": event}))
        for event in stream
    ]
    return [event.payload for event in events if event is not None]


def test_a_call_that_began_without_an_input_size_takes_the_one_its_delta_reports():
    """An endpoint translated from chat completions knows the input only as the answer ends."""
    empty = {"input_tokens": 0, "output_tokens": 0}
    counts = {
        "input_tokens": 100,
        "cache_read_input_tokens": 48_000,
        "cache_creation_input_tokens": 0,
    }
    size = {"usage": {**counts, "output_tokens": 7}, "usage_id": "msg_1"}
    assert _claude_call_usage(empty, {**counts, "output_tokens": 7}) == [size]
    # A size that follows the last output count is still reported, once.
    assert _claude_call_usage(
        empty, {"output_tokens": 7}, {**counts, "output_tokens": 7}, {**counts, "output_tokens": 7}
    ) == [{"usage": {"output_tokens": 7}, "usage_id": "msg_1"}, size]
    # A request answered wholly from the cache has a size.
    cached = {"input_tokens": 0, "cache_read_input_tokens": 48_000, "output_tokens": 7}
    assert _claude_call_usage(empty, cached) == [{"usage": cached, "usage_id": "msg_1"}]


def test_the_size_of_a_call_through_our_chat_translator_reaches_the_context_and_the_stats():
    """Upstream counts arrive last, so ``message_start`` and every block line carry zeros."""
    translator = OpenAIToAnthropicStreamTranslator(model="m")
    chunks = [
        {"choices": [{"index": 0, "delta": {"content": "Done."}}]},
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
        {
            "choices": [],
            "usage": {
                "prompt_tokens": 50_900,
                "completion_tokens": 7,
                "prompt_tokens_details": {"cached_tokens": 48_000},
            },
        },
    ]
    frames = [f for c in chunks for f in translator.feed(f"data: {json.dumps(c)}\n\n".encode())]
    frames.extend(translator.finalize())
    stream = [json.loads(frame.split(b"data: ", 1)[1]) for frame in frames]
    lines = [{"type": "stream_event", "event": event} for event in stream]
    # The CLI writes a block's whole line as the block ends, with the usage of the start.
    content = [{"type": "text", "text": "Done."}]
    block = {"type": "assistant", "message": {**stream[0]["message"], "content": content}}
    ended = next(i for i, event in enumerate(stream) if event["type"] == "content_block_stop")
    lines.insert(ended, block)

    runtime = ClaudeCodeRuntime()
    events = [e for line in lines if (e := runtime.parse_event(json.dumps(line))) is not None]
    rows = _rows(events)
    [message] = [e.payload for e in events if e.event_type == "message"]
    assert message["usage"]["input_tokens"] == 0
    profile = ContextProfileAccumulator(attempt_id=1, job_id="ajob_1")
    profile.extend(rows)
    assert profile.finish()["summary"]["latest_prompt_tokens"] == 50_900
    stats = AttemptStatsAccumulator(attempt_id=1, job_id="ajob_1")
    stats.extend(rows)
    rollup = stats.finish()
    # Claude Code counts cache reads beside the input.
    assert (rollup.input_tokens, rollup.cache_read_tokens) == (2_900, 48_000)
    assert rollup.output_tokens == 7


def test_a_call_with_no_input_size_anywhere_reports_its_output_alone():
    empty = {"input_tokens": 0, "output_tokens": 0}
    output = {"usage": {"output_tokens": 7}, "usage_id": "msg_1"}
    assert _claude_call_usage(empty, {"input_tokens": 0, "output_tokens": 7}) == [output]
    assert _claude_call_usage(empty, {"input_tokens": "many", "output_tokens": 7}) == [output]


@pytest.mark.parametrize("start", [{"input_tokens": 3}, {"cache_read_input_tokens": 3}])
def test_a_call_that_began_with_its_input_size_keeps_it(start):
    """The delta restates the input, and a gateway may count it another way."""
    assert _claude_call_usage(start, {"input_tokens": 90, "output_tokens": 7}) == [
        {"usage": {"output_tokens": 7}, "usage_id": "msg_1"}
    ]


@pytest.mark.parametrize(
    "delta",
    [
        {"type": "message_delta", "usage": {"output_tokens": "9"}},
        {"type": "message_delta", "usage": {"output_tokens": True}},
    ],
)
def test_a_delta_without_a_usable_output_count_adds_nothing(delta):
    runtime = ClaudeCodeRuntime()
    start = {"type": "message_start", "message": {"id": "msg_1", "usage": {"input_tokens": 3}}}
    assert runtime.parse_event(json.dumps({"type": "stream_event", "event": start})) is None
    assert runtime.parse_event(json.dumps({"type": "stream_event", "event": delta})) is None


def _rows(events: list[NormalizedEvent]) -> list[dict[str, Any]]:
    """``events`` as the ledger's rows of one attempt."""
    return [
        {"event_type": event.event_type, "payload": event.payload, "seq": seq, "id": seq}
        for seq, event in enumerate(events, start=1)
    ]


def _translated_call(message_id: str, *deltas: dict[str, Any]) -> list[dict[str, Any]]:
    """A streamed call that counts its input only as it ends, with its one block's line."""
    empty = {"input_tokens": 0, "output_tokens": 0}
    message = {"id": message_id, "model": "m", "usage": empty}
    start = {"type": "message_start", "message": message}
    block = {**message, "content": [{"type": "text", "text": "Working."}]}
    ends = [{"type": "message_delta", "usage": usage} for usage in deltas]
    streamed = [{"type": "stream_event", "event": event} for event in (start, *ends)]
    return [streamed[0], {"type": "assistant", "message": block}, *streamed[1:]]


def test_a_stopped_turn_on_a_translated_model_adds_the_input_of_its_finished_calls():
    """No ``result`` line gives the turn's total, so the calls' own counts are the total."""
    lines = [
        *_translated_call("msg_1", {"input_tokens": 100, "output_tokens": 7}),
        *_translated_call(
            "msg_2", {"input_tokens": 40, "cache_read_input_tokens": 90, "output_tokens": 5}
        ),
        # Stopped while it was answered: the endpoint never counted it.
        *_translated_call("msg_3"),
    ]
    runtime = ClaudeCodeRuntime()
    events = [e for line in lines if (e := runtime.parse_event(json.dumps(line))) is not None]
    stats = AttemptStatsAccumulator(attempt_id=1, job_id="ajob_1")
    stats.extend(_rows(events))
    rollup = stats.finish()
    assert (rollup.input_tokens, rollup.cache_read_tokens) == (140, 90)
    assert rollup.output_tokens == 12


def test_a_message_the_claude_cli_wrote_itself_is_no_model_request():
    """The pinned 2.1.337 gives its own messages the model ``<synthetic>`` and counts of 0."""
    [own] = [line for line in _rename_turn() if line["type"] == "assistant"]
    assert (own["message"]["model"], own["message"]["usage"]["input_tokens"]) == ("<synthetic>", 0)
    call = {
        "id": "msg_1",
        "model": "m",
        "usage": {"input_tokens": 1_210, "output_tokens": 1},
        "content": [{"type": "text", "text": "Hi."}],
    }
    unsized = {**call, "id": "msg_2", "usage": {"input_tokens": 0, "output_tokens": 0}}

    def summary(*lines: dict[str, Any]) -> dict[str, Any]:
        runtime = ClaudeCodeRuntime()
        events = [e for line in lines if (e := runtime.parse_event(json.dumps(line))) is not None]
        profile = ContextProfileAccumulator(attempt_id=1, job_id="ajob_1")
        profile.extend([*_rows(events), {"event_type": "lifecycle", "payload": {}, "seq": 9}])
        return profile.finish()["summary"]

    sized = summary({"type": "assistant", "message": call}, own)
    assert (sized["main_requests"], sized["latest_prompt_tokens"]) == (1, 1_210)
    # A model's own answer without a size is still a request, of an unknown size.
    unknown = summary({"type": "assistant", "message": unsized}, own)
    assert (unknown["main_requests"], unknown["latest_prompt_tokens"]) == (1, None)


def _pi_contract_lines() -> list[str]:
    """Return the sanitized pi ``--mode json`` stream, line by line."""
    return (_FIXTURES / "pi_stream_contract.jsonl").read_text().splitlines()


def test_pi_contract_stream_maps_to_the_normalized_kinds():
    """pi's stream normalizes, and the deltas that built each block do not."""
    runtime = PiRuntime(clock=_Clock(step=1.0))
    events = [event for line in _pi_contract_lines() for event in runtime.parse_events(line)]
    answer = next(event for event in events if event.event_type == "message")
    assert _pieces(events) == [
        (answer.payload["preview_id"], "PWD_OK: "),
        (answer.payload["preview_id"], "synthetic agent loop round trip complete."),
    ]
    kinds = [event.event_type for event in events if event.payload.get("protocol") != REPLY_PREVIEW]
    assert kinds == [
        "lifecycle",  # session
        "thinking",
        "tool_use",
        "usage",  # end of the assistant message that made the call
        "tool_result",
        "message",  # the answer
        "usage",
        "lifecycle",  # agent_end
    ]
    assert "raw" not in kinds, "the recorded pi format should be fully recognized"

    # Tool events keep the keys the runner and the UI look for.
    tool_use = next(e for e in events if e.event_type == "tool_use")
    assert tool_use.payload["name"] == "bash"
    assert tool_use.payload["id"] == "synthetic-tool-call-1"
    assert tool_use.payload["input"] == {"command": "pwd"}
    tool_result = next(e for e in events if e.event_type == "tool_result")
    assert tool_result.payload["tool_use_id"] == "synthetic-tool-call-1"
    # The runner's blocked-egress detection reads exactly these two.
    assert tool_result.payload["is_error"] is False
    assert "/workspace" in tool_result.payload["content"]

    # Token counts are surfaced; the zero-filled cost block is not.
    usage = [e for e in events if e.event_type == "usage"][-1]
    assert usage.payload["input_tokens"] == 12
    assert usage.payload["output_tokens"] == 8
    assert usage.payload["cache_read_tokens"] == 4
    assert "cost" not in usage.payload

    # Every block of one response, and its usage, carry pi's ``responseId``.
    # Against the gateway that id is the chat-completion id the request is
    # logged under, so it is what the inspector asks the gateway for.
    assert [
        (e.event_type, e.payload.get("usage_id"))
        for e in events
        if e.event_type in {"thinking", "tool_use", "message", "usage"}
    ] == [
        ("thinking", "synthetic-response-1"),
        ("tool_use", "synthetic-response-1"),
        ("usage", "synthetic-response-1"),
        ("message", "synthetic-response-2"),
        ("usage", "synthetic-response-2"),
    ]


def _pi_answer(content: str) -> dict[str, object]:
    """Normalize one completed pi answer block and return its payload."""
    block = {"type": "text_end", "contentIndex": 0, "content": content}
    (event,) = PiRuntime().parse_events(
        json.dumps({"type": "message_update", "assistantMessageEvent": block, "message": {}})
    )
    assert event.event_type == "message"
    return event.payload


def test_pi_answer_preserves_content_past_4000_characters():
    """A long pi answer survives normalization whole, as Claude's does."""
    content = "repository detail\n" * 500 + "END OF CONTENT"
    payload = _pi_answer(content)
    assert payload["text"] == content
    assert payload.get("truncated") is not True


def test_pi_answer_is_bounded_only_by_the_shared_event_limit():
    """Past the shared payload bound the answer is clipped and says so."""
    payload = _pi_answer("x" * (MAX_EVENT_PAYLOAD_BYTES + 1))
    assert payload["truncated"] is True
    assert str(payload["text"]).endswith(TRUNCATION_NOTICE)


def test_pi_failed_tool_result_reports_the_error_flag():
    """A failing tool call is flagged, so the runner can count and report it."""
    line = json.dumps(
        {
            "type": "message_end",
            "message": {
                "role": "toolResult",
                "toolCallId": "synthetic-tool-call-9",
                "toolName": "bash",
                "content": [{"type": "text", "text": "curl: (7) Failed to connect"}],
                "isError": True,
            },
        }
    )
    (event,) = PiRuntime().parse_events(line)
    assert event.event_type == "tool_result"
    assert event.payload["is_error"] is True
    assert "exit_code" not in event.payload


@pytest.mark.parametrize(
    ("output", "end", "result", "code"),
    [
        ("x" * 10_000, "\n\nCommand exited with code 3", {}, 3),
        ("", "Command exited with code 127", {}, 127),
        ("x", "\n\nCommand timed out after 5 seconds", {}, None),
        ("Command exited with code 3", "\n\nCommand aborted", {}, None),
        ("x", "\n\nCommand exited with code 3", {"isError": False}, None),
        ("x", "\n\nCommand exited with code 3", {"toolName": "read"}, None),
    ],
    ids=["long", "no output", "timed out", "aborted", "no error", "no command"],
)
def test_pis_failed_command_keeps_the_exit_code_that_ends_its_result(output, end, result, code):
    """The end of a long result is not kept, and only it names the code."""
    message = {
        "role": "toolResult",
        "toolCallId": "c-1",
        "toolName": "bash",
        "content": [{"type": "text", "text": output + end}],
        "isError": True,
        **result,
    }
    (event,) = PiRuntime().parse_events(json.dumps({"type": "message_end", "message": message}))
    kept = cut_once_masked(event.payload, SecretRedactor({}))
    assert kept.get("exit_code") == code
    assert len(kept["content"]) < 4_100


@pytest.mark.parametrize("message", [{}, {"responseId": 7}])
def test_pi_without_a_response_id_claims_no_identity(message):
    """A response pi could not name stays unattributed rather than blank."""
    record = {
        "type": "message_update",
        "assistantMessageEvent": {"type": "text_end", "contentIndex": 0, "content": "hi"},
        "message": message,
    }
    (event,) = PiRuntime().parse_events(json.dumps(record))
    assert event.event_type == "message"
    assert "usage_id" not in event.payload


def test_pi_unknown_block_kind_is_reported_once_not_per_token():
    """A new sub-event degrades to one diagnostic, not one row per delta."""
    runtime = PiRuntime()
    line = json.dumps({"type": "message_update", "assistantMessageEvent": {"type": "citation_end"}})
    assert [event.event_type for event in runtime.parse_events(line)] == ["raw"]
    assert runtime.parse_events(line) == []
    # A fresh job starts over: the suppression is per-run state.
    assert [event.event_type for event in PiRuntime().parse_events(line)] == ["raw"]


def test_pi_unknown_line_types_still_become_raw():
    """Promotion to Tier 1 keeps the never-drop-a-line contract."""
    runtime = PiRuntime()
    for line in ('{"type":"brand_new_thing","x":1}', "not json at all", "[1,2,3]"):
        assert [event.event_type for event in runtime.parse_events(line)] == ["raw"]
    assert runtime.parse_events("   ") == []


def _pi_1x_lines() -> list[str]:
    """pi 1.2.0's ``--mode json`` stream, recorded against a fake gateway, sanitized."""
    return (_FIXTURES / "pi_1x_stream_contract.jsonl").read_text().splitlines()


def test_pi_1x_stream_maps_to_the_same_kinds_as_0_73_1():
    """The package pi moved to reports a turn as the image's 0.73.1 does."""
    runtime = PiRuntime(clock=_Clock(step=1.0))
    released = [
        (json.loads(line)["type"], event)
        for line in _pi_1x_lines()
        for event in runtime.parse_events(line)
    ]
    events = [event for _kind, event in released]
    kinds = [event.event_type for event in events if event.payload.get("protocol") != REPLY_PREVIEW]
    assert kinds == [
        "lifecycle",  # session
        "thinking",
        "tool_use",
        "usage",
        "tool_result",
        "message",
        "usage",
        "lifecycle",  # agent_end
    ]
    answer = next(event for event in events if event.event_type == "message")
    assert answer.payload["text"] == "PWD_OK: synthetic agent loop round trip complete."
    tool_use = next(event for event in events if event.event_type == "tool_use")
    assert (tool_use.payload["name"], tool_use.payload["input"]) == ("bash", {"command": "pwd"})
    # From 0.84.0 only ``message_end`` names the response, so blocks wait for
    # it: the inspector groups a response's thinking, calls and text by this id
    # and asks the gateway for the request under it; without the wait every
    # block of a 1.x turn would stand alone.
    assert [
        (kind, event.event_type, event.payload.get("usage_id"))
        for kind, event in released
        if event.event_type in {"thinking", "tool_use", "message", "usage"}
    ] == [
        ("message_end", "thinking", "synthetic-response-1"),
        ("message_end", "tool_use", "synthetic-response-1"),
        ("message_end", "usage", "synthetic-response-1"),
        ("message_end", "message", "synthetic-response-2"),
        ("message_end", "usage", "synthetic-response-2"),
    ]


def test_pi_a_run_it_retries_is_not_the_turns_outcome():
    """From 0.75.4 pi ends a failed run, then runs it again itself."""
    runtime = PiRuntime()
    failed = {"role": "assistant", "stopReason": "error", "errorMessage": "500: transient"}
    assert (
        runtime.parse_events(
            json.dumps({"type": "agent_end", "messages": [failed], "willRetry": True})
        )
        == []
    )
    [notice] = runtime.parse_events(
        json.dumps(
            {
                "type": "auto_retry_start",
                "attempt": 1,
                "maxAttempts": 3,
                "delayMs": 2000,
                "errorMessage": "500: transient",
            }
        )
    )
    # The event of Claude Code's retries, which Chat shows with the time to the next try.
    assert notice.event_type == "lifecycle"
    assert notice.payload == {
        "phase": "api_retry",
        "attempt": 1,
        "max_retries": 3,
        "retry_delay_ms": 2000,
        "message": "500: transient",
    }
    for kind in ("auto_retry_end", "entry_appended", "agent_settled"):
        assert runtime.parse_events(json.dumps({"type": kind})) == []
    answered = {"role": "assistant", "stopReason": "stop"}
    final = runtime.parse_events(
        json.dumps({"type": "agent_end", "messages": [answered], "willRetry": False})
    )
    assert [(event.event_type, event.payload) for event in final] == [
        ("lifecycle", {"phase": "result"})
    ]


@pytest.mark.parametrize(
    ("reasons", "ends_as"),
    [
        (["length"], ("error", "pi stopped: the answer reached the model's output limit.")),
        # pi answers a tool call that was cut off, and the model goes on.
        (["length", "stop"], ("lifecycle", None)),
        (
            ["toolUse", "length"],
            ("error", "pi stopped: the answer reached the model's output limit."),
        ),
    ],
)
def test_pi_says_that_its_answer_was_cut_off(reasons, ends_as):
    messages = [{"role": "assistant", "stopReason": reason} for reason in reasons]
    [event] = PiRuntime().parse_events(json.dumps({"type": "agent_end", "messages": messages}))
    assert (event.event_type, event.payload.get("text")) == ends_as


def test_pi_1x_blocks_of_a_message_that_never_ended_still_come_out():
    """A stream stopped before ``message_end`` shows what it completed."""
    runtime = PiRuntime()
    text_end = {"type": "text_end", "contentIndex": 0, "content": "partial answer"}
    assert (
        runtime.parse_events(
            json.dumps({"type": "message_update", "assistantMessageEvent": text_end})
        )
        == []
    )
    aborted = {"role": "assistant", "stopReason": "aborted", "errorMessage": "aborted"}
    events = runtime.parse_events(
        json.dumps({"type": "agent_end", "messages": [aborted], "willRetry": False})
    )
    assert [event.event_type for event in events] == ["message", "error"]
    assert events[0].payload["text"] == "partial answer"


def test_pi_system_prompt_is_not_part_of_the_conversation():
    """1.x reports its system prompt as a message; the thread does not show it."""
    line = json.dumps(
        {
            "type": "message_end",
            "message": {"role": "system", "content": "", "sections": {"preamble": "You are"}},
        }
    )
    assert PiRuntime().parse_events(line) == []


def test_claude_points_at_the_gateway_and_disables_telemetry():
    """The agent talks to our gateway with the job's token and phones nobody."""
    argv, env = ClaudeCodeRuntime().prepare_live(
        workdir="/tmp/x",
        model="glm-5.1",
        model_base_url=MessagesBaseUrl("https://gateway.example.com/v1"),
        credential="ajt.a.b",
        cli_version="2.1.337",
    )
    # Prompts arrive on stdin, as stream-json, and each is echoed when read.
    assert argv[:5] == ["claude", "-p", "--input-format", "stream-json", "--replay-user-messages"]
    assert "--output-format" in argv and "stream-json" in argv
    # Ignore both user-level and committed .mcp.json servers. Platform MCP is
    # supplied explicitly later; the effective set here must stay empty.
    assert "--strict-mcp-config" in argv
    assert argv[argv.index("--setting-sources") + 1] == "user"
    # Nothing but the driver writes into the session (2.1.337's messaging socket).
    assert json.loads(argv[argv.index("--settings") + 1]) == {"crossSessionInbound": "refuse"}
    # A resumed session takes this launch's instructions, not the first one's.
    assert argv[argv.index("--system-prompt-snapshot") + 1] == "off"
    # Every tool up front, the task list included, as before 2.1.337.
    assert env["ENABLE_TOOL_SEARCH"] == "false"
    assert env["CLAUDE_CODE_ENABLE_TODO_TOOLS"] == "1"
    assert env["ANTHROPIC_BASE_URL"] == "https://gateway.example.com"
    assert env["ANTHROPIC_API_KEY"] == "ajt.a.b"
    assert env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] == "1"
    assert env["DISABLE_AUTOUPDATER"] == "1"
    # The flag that makes the CLI stream its answer while it is written.
    assert "--include-partial-messages" in argv
    # Auto, an unset effort, invokes exactly as before: no flag.
    assert "--effort" not in argv
    # Subagents use the concrete granted model, not an ``inherit`` sentinel.
    assert env["CLAUDE_CODE_SUBAGENT_MODEL"] == "glm-5.1"


def test_codex_config_targets_the_gateway():
    """Codex is pointed at the gateway through command-line provider flags."""
    argv, env = CodexRuntime().prepare_live(
        workdir="/tmp/x",
        model="glm-5.1",
        model_base_url=ExactBaseUrl("http://localhost:8000/v1"),
        credential="ajt.a.b",
    )
    assert argv[: len(NATIVE_LAUNCHER) + 1] == [*NATIVE_LAUNCHER, "codex"]
    assert argv[-1] == "app-server"
    assert env["CODEX_API_KEY"] == "ajt.a.b"

    joined = " ".join(argv)
    assert 'model_provider="hybridinference"' in joined
    assert 'model_providers.hybridinference.name="HybridInference"' in joined
    assert 'base_url="http://localhost:8000/v1"' in joined
    assert 'model_providers.hybridinference.env_key="CODEX_API_KEY"' in joined
    # Codex removed chat wire support upstream (openai/codex#7782); the gateway
    # serves /v1/responses. `chat` here would fail every turn.
    assert 'wire_api="responses"' in joined
    # Codex's own four tries give up after 20 seconds, before a release has replaced the relay.
    assert "model_providers.hybridinference.request_max_retries=6" in argv
    # Auto adds no effort override.
    assert not any(part.startswith("model_reasoning_effort") for part in argv)


def test_codex_keeps_its_native_state_in_the_state_root():
    """The app-server's sessions live in the retained state; resume is an RPC."""
    argv, env = CodexRuntime().prepare_live(
        workdir="/tmp/x",
        model="glm-5.1",
        model_base_url=connection_url("codex"),
        credential="ajt.a.b",
        session_state_dir="/agent-state",
        resume_session_id="codex-thread-123",
    )
    assert env["CODEX_HOME"] == "/agent-state"
    assert "codex-thread-123" not in argv


def test_pi_runtime_targets_the_gateway_through_its_wrapper():
    """pi is invoked via the wrapper, with everything the wrapper needs."""
    runtime = PiRuntime()
    argv, env = runtime.prepare_live(
        workdir="/tmp/x",
        model="glm-5.1",
        model_base_url=connection_url(runtime.name),
        credential="ajt.a.b",
    )

    assert argv[0] == "pi-freeinference"
    assert runtime.binary == "pi-freeinference"
    assert argv[argv.index("--model") + 1] == "glm-5.1"
    # Prompts arrive over RPC; none is ever an argument.
    assert "--mode" in argv and argv[argv.index("--mode") + 1] == "rpc"
    assert "-p" not in argv
    assert "--no-session" not in argv
    # The pinned pi release implements MCP through executable extensions,
    # including extensions committed under .pi/.
    assert "--no-extensions" in argv
    # Everything the wrapper reads to build ~/.pi/agent/models.json.
    assert env["OPENAI_BASE_URL"] == "https://gw.example/v1"
    assert env["OPENAI_API_KEY"] == "ajt.a.b"
    assert env["PI_GATEWAY_MODEL"] == "glm-5.1"
    # Auto leaves the provider entry alone: declaring the model as reasoning
    # would make pi send `medium` always.
    assert "--thinking" not in argv
    assert "PI_GATEWAY_REASONING" not in env


def test_pi_native_session_is_persisted_and_resumed_explicitly():
    runtime = PiRuntime()
    (event,) = runtime.parse_events(
        json.dumps({"type": "session", "id": "pi-session-123", "version": 3})
    )
    assert event.payload["session_id"] == "pi-session-123"
    assert runtime.session_id == "pi-session-123"

    argv, env = runtime.prepare_live(
        workdir="/tmp/x",
        model="glm-5.1",
        model_base_url=connection_url(runtime.name),
        credential="ajt.a.b",
        session_state_dir="/agent-state",
        resume_session_id="pi-session-123",
    )
    assert argv[argv.index("--session-dir") + 1] == "/agent-state"
    assert argv[argv.index("--session") + 1] == "pi-session-123"
    assert env["PI_CODING_AGENT_DIR"] == "/run/agent-activation/pi"
    assert env["JITI_FS_CACHE"] == "false"
    assert env["NODE_DISABLE_COMPILE_CACHE"] == "1"


@pytest.mark.parametrize(
    "runtime",
    [CodexRuntime(), PiRuntime(), OpencodeRuntime(), KiloRuntime()],
    ids=["codex", "pi", "opencode", "kilo"],
)
def test_mcp_config_fails_closed_without_an_isolated_relay(runtime):
    """A run whose relay is missing is refused rather than dropping its servers."""
    config = RuntimeMCPConfig(server_ids=("repository-supplied-server",))

    with pytest.raises(RuntimeMCPUnavailableError) as raised:
        runtime.prepare_live(
            workdir="/tmp/x",
            model="glm-5.1",
            model_base_url=connection_url(runtime.name),
            credential="mcp-secret-must-not-leak",
            mcp_config=config,
        )

    # Server ids and credentials do not enter an error that may reach job logs.
    assert "repository-supplied-server" not in str(raised.value)
    assert "mcp-secret-must-not-leak" not in str(raised.value)


def test_a_sandbox_managered_runtime_emits_only_relay_endpoints_and_no_credential():
    """The same rule, for the adapter that does resolve servers."""
    argv, env = ClaudeCodeRuntime().prepare_live(
        workdir="/tmp/x",
        model="glm-5.1",
        model_base_url=connection_url("claude-code"),
        credential="agr-inference-grant-must-not-leak",
        mcp_config=RuntimeMCPConfig(
            server_ids=("github",),
            base_url="http://agent-mcp:8000",
            credential="mcp-token-must-not-leak",
        ),
    )
    rendered = " ".join(argv)

    assert "mcp-token-must-not-leak" not in rendered
    assert "agr-inference-grant-must-not-leak" not in rendered
    assert env["AGENT_MCP_TOKEN"] == "mcp-token-must-not-leak"
    assert env["ANTHROPIC_API_KEY"] == "agr-inference-grant-must-not-leak"
    assert env["AGENT_MCP_TOKEN"] != env["ANTHROPIC_API_KEY"]
    server = _mcp_config_of(argv)["mcpServers"][MERGED_MCP_SERVER_NAME]
    assert server["url"] == "http://agent-mcp:8000/v1/agent/mcp"
    assert "--strict-mcp-config" in argv

    # The remote idle timer, five minutes by default, must not cancel a slow tool.
    idle_ms = int(env["CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT"])
    assert idle_ms > 10 * 60 * 1000
    assert idle_ms <= int(env["MCP_TOOL_TIMEOUT"])
    assert server["timeout"] >= idle_ms


@pytest.mark.parametrize(
    "runtime",
    [ClaudeCodeRuntime(), CodexRuntime(), PiRuntime(), OpencodeRuntime(), KiloRuntime()],
    ids=["claude", "codex", "pi", "opencode", "kilo"],
)
def test_runtime_credentials_stay_out_of_process_arguments(runtime):
    """The model-scoped token is environment-only, never argv/log material."""
    credential = "ajt.secret.value"
    argv, _env = runtime.prepare_live(
        workdir="/tmp/x",
        model="glm-5.1",
        model_base_url=connection_url(runtime.name),
        credential=credential,
        mcp_config=RuntimeMCPConfig(),
    )

    assert all(credential not in argument for argument in argv)


def test_opencode_runtime_targets_the_gateway_through_its_wrapper():
    """OpenCode is invoked via the wrapper, with everything it needs."""
    runtime = OpencodeRuntime()
    argv, env = runtime.prepare_live(
        workdir="/tmp/x",
        model="glm-5.1",
        model_base_url=connection_url(runtime.name),
        credential="ajt.a.b",
    )

    # The bridge runs the wrapper's `serve`; the host checks for the wrapper.
    assert argv == ["http-agent-live-bridge", "opencode"]
    assert runtime.binary == "opencode-freeinference"
    assert env["OPENAI_BASE_URL"] == "https://gw.example/v1"
    assert env["OPENAI_API_KEY"] == "ajt.a.b"
    assert env["OPENCODE_GATEWAY_MODEL"] == "glm-5.1"
    assert env["AGENT_LIVE_WORKDIR"] == "/tmp/x"


def test_opencode_native_session_id_and_xdg_state_are_explicit():
    _argv, env = OpencodeRuntime().prepare_live(
        workdir="/tmp/x",
        model="glm-5.1",
        model_base_url=connection_url("opencode"),
        credential="ajt.a.b",
        session_state_dir="/agent-state",
        resume_session_id="ses_open_123",
    )
    assert env["AGENT_LIVE_SESSION_ID"] == "ses_open_123"
    assert env["XDG_DATA_HOME"] == "/agent-state/opencode/data"
    assert env["OPENCODE_FREEINFERENCE_CONFIG_DIR"] == "/run/agent-activation/opencode"


def test_system_telemetry_does_not_become_408_milestones():
    """A progress counter must not enter the event log once per emission."""
    runtime = ClaudeCodeRuntime()
    line = json.dumps({"type": "system", "subtype": "brand_new_counter", "session_id": "s1"})

    first = runtime.parse_event(line)
    assert first is not None
    assert first.event_type == "raw", "an unclassified subtype must not pass as a milestone"
    assert "brand_new_counter" in first.payload["reason"]

    for _ in range(407):
        assert runtime.parse_event(line) is None, "repeats must be suppressed, not stored"


# Shapes copied from staging's event log (claude-code 2.1.300), ids shortened.
_KNOWN_SILENT_LINES = [
    {"type": "system", "subtype": "status", "status": "requesting", "session_id": "s"},
    {
        "type": "tool_progress",
        "tool_use_id": "t1-heartbeat-0",
        "tool_name": "mcp__session__x",
        "elapsed_time_seconds": 30,
        "heartbeat": True,
    },
    # The CLI's own heartbeat, from the pinned 2.1.337's SDK types.
    {"type": "keep_alive"},
    {
        "type": "control_request",
        "request_id": "r1",
        "request": {"subtype": "can_use_tool", "tool_name": "AskUserQuestion", "input": {}},
    },
]


@pytest.mark.parametrize(
    "record", _KNOWN_SILENT_LINES, ids=lambda r: str(r.get("subtype") or r["type"])
)
def test_understood_telemetry_is_not_reported_as_unclassified(record):
    """Lines the adapter understands are not stored, not even once per job."""
    assert ClaudeCodeRuntime().parse_event(json.dumps(record)) is None


def test_an_unknown_type_is_reported_once_per_job():
    """A heartbeat of an unknown type must not be stored per emission either."""
    runtime = ClaudeCodeRuntime()
    line = json.dumps({"type": "brand_new_heartbeat", "elapsed_time_seconds": 30})

    first = runtime.parse_event(line)
    assert first is not None and first.event_type == "raw"
    assert first.payload["reason"] == "unknown type 'brand_new_heartbeat'"
    assert all(runtime.parse_event(line) is None for _ in range(50))
    other = runtime.parse_event(json.dumps({"type": "another_new_type"}))
    assert other is not None and other.event_type == "raw"


def _rename_turn() -> list[dict]:
    """The pinned 2.1.337's lines for a prompt of ``/rename Rattle language examples``."""
    path = _FIXTURES / "claude_rename_turn.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_the_name_a_claude_session_is_given_is_reported_for_the_conversations_title():
    """``session_title_changed`` carries the name; the rest of the turn is as before."""
    runtime = ClaudeCodeRuntime()
    events = [runtime.parse_event(json.dumps(record)) for record in _rename_turn()]

    named, init, answer, result = events
    assert named is not None and named.event_type == "lifecycle"
    assert named.payload == {"phase": "session_title", "title": "Rattle language examples"}
    assert init is not None and init.payload["phase"] == "init"
    assert answer is not None and answer.payload["text"] == (
        "Session renamed to: Rattle language examples"
    )
    assert result is not None and result.payload["phase"] == "result"


@pytest.mark.parametrize("title", ["   ", 7])
def test_a_claude_session_name_with_no_text_is_not_reported(title):
    named = {**_rename_turn()[0], "title": title}
    assert ClaudeCodeRuntime().parse_event(json.dumps(named)) is None


def test_a_long_claude_session_name_is_reported_bounded():
    named = {**_rename_turn()[0], "title": "x" * 500}
    event = ClaudeCodeRuntime().parse_event(json.dumps(named))
    assert event is not None
    # The runner cuts it once it is masked.
    shown = cut_once_masked(event.payload, SecretRedactor({}))
    assert shown == {"phase": "session_title", "title": "x" * MAX_SESSION_TITLE_CHARS}


def _init(payload: dict[str, object]) -> dict[str, object]:
    """Parse one synthetic init event and return the payload we stored."""
    runtime = ClaudeCodeRuntime()
    event = runtime.parse_event(json.dumps({"type": "system", "subtype": "init", **payload}))
    assert event is not None and event.event_type == "lifecycle"
    return event.payload


def test_real_milestones_still_arrive_as_lifecycle():
    """The allowlisted subtypes keep their phase, model and runtime version."""
    payload = _init(
        {
            "session_id": "sess-1",
            "model": "glm-5.1",
            "claude_code_version": "2.1.220",
            "permissionMode": "bypassPermissions",
            "tools": ["Bash", "Read", "Read", "mcp__relay__search"],
            "mcp_servers": [{"name": "relay", "status": "connected"}],
        }
    )
    assert payload["phase"] == "init"
    assert payload["model"] == "glm-5.1"
    assert payload["runtime_version"] == "2.1.220"
    assert payload["harness"] == {
        "tools": ["Bash", "Read", "mcp__relay__search"],
        "mcp_servers": [{"name": "relay", "status": "connected"}],
        "permission_mode": "bypassPermissions",
    }

    compacted = ClaudeCodeRuntime().parse_event(
        json.dumps({"type": "system", "subtype": "compact_boundary"})
    )
    assert compacted is not None and compacted.event_type == "lifecycle"


def test_init_without_a_harness_report_carries_none():
    """A runtime that says nothing about itself gets no empty inventory."""
    assert "harness" not in _init({"model": "glm-5.1"})
    assert "harness" not in _init({"tools": [], "mcp_servers": [], "permissionMode": "  "})


def test_subagent_init_is_not_the_sessions_inventory():
    """A subagent emits init too, for a narrower menu, and is not the session."""
    payload = _init(
        {
            "parent_tool_use_id": "toolu_1",
            "permissionMode": "bypassPermissions",
            "tools": ["Read"],
        }
    )
    assert "harness" not in payload


def test_harness_inventory_keeps_only_what_it_can_attribute():
    """Entries the CLI did not send in the stated shape name nothing."""
    payload = _init(
        {
            "tools": ["Bash", 7, None, {"name": "Read"}, "   "],
            "mcp_servers": [{"status": "connected"}, "relay", {"name": "ok"}],
            "permissionMode": 7,
        }
    )
    assert payload["harness"] == {
        "tools": ["Bash"],
        "mcp_servers": [{"name": "ok", "status": None}],
    }


def test_harness_tools_are_bounded_and_say_so():
    """The bound is reported, so a short list is never a short menu."""
    over = _init({"tools": [f"tool-{index}" for index in range(MAX_INIT_TOOLS + 1)]})["harness"]
    assert isinstance(over, dict)
    assert len(over["tools"]) == MAX_INIT_TOOLS
    assert over["tools_truncated"] is True

    exact = _init({"tools": [f"tool-{index}" for index in range(MAX_INIT_TOOLS)]})["harness"]
    assert isinstance(exact, dict)
    assert len(exact["tools"]) == MAX_INIT_TOOLS
    assert "tools_truncated" not in exact


# ── MCP wiring ported from the gateway at H4 ──────────────────────────
#
# These lived in the gateway's ``test_agent_mcp.py`` and pin what nothing above
# covered: the flag that shuts out a repository's own servers when a job
# requests none, and which runtimes may claim MCP at all. The relay base url's
# one normalisation is shared by every adapter (``AgentRuntime.relay_urls``) and
# pinned by ``test_a_wrapper_runtime_publishes_the_relay_urls_and_the_token_reference``.

_MCP_GATEWAY = "http://backend:8080"


def _mcp_argv(*server_ids: str) -> list[str]:
    """Build the Claude Code invocation for a job with these servers."""
    argv, _env = ClaudeCodeRuntime().prepare_live(
        workdir="/tmp/x",
        model="glm-5.1",
        model_base_url=connection_url("claude-code"),
        credential="mcp-secret-must-not-leak",
        mcp_config=RuntimeMCPConfig(server_ids=server_ids),
    )
    return argv


def _mcp_config_of(argv: list[str]) -> dict:
    return json.loads(argv[argv.index("--mcp-config") + 1])


def test_repository_supplied_mcp_config_is_shut_out_even_with_no_servers():
    """The repository is untrusted input and may not add its own servers."""
    argv = _mcp_argv()
    assert "--strict-mcp-config" in argv
    assert _mcp_config_of(argv) == {"mcpServers": {}}


def test_requesting_mcp_with_no_relay_address_refuses_rather_than_guessing():
    """**The failure this separation makes possible, refused explicitly.**"""
    with pytest.raises(RuntimeMCPUnavailableError):
        ClaudeCodeRuntime().prepare_live(
            workdir="/tmp/x",
            model="glm-5.1",
            model_base_url=connection_url("claude-code"),
            credential="inference-credential",
            mcp_config=RuntimeMCPConfig(server_ids=("github",)),
        )


def test_only_runtimes_that_can_also_shut_out_repo_config_report_mcp():
    """The claim is "both halves", so a runtime that has only one does not make it."""
    assert runtimes_supporting_mcp() == ["claude-code", "codex", "kilo", "opencode", "pi"]


def test_pi_loads_the_images_bridge_and_nothing_else():
    """The only extension pi may load is the one the image was built with."""
    argv, env = PiRuntime().prepare_live(
        workdir="/w",
        model="glm-5.1",
        model_base_url=connection_url("pi"),
        credential="inference-credential",
        mcp_config=RuntimeMCPConfig(
            server_ids=("github",),
            base_url=_MCP_GATEWAY,
            credential="mcp-token",
        ),
    )
    assert "--no-extensions" in argv
    assert argv[argv.index("-e") + 1].endswith("pi-mcp-bridge.ts")
    assert json.loads(env["AGENT_MCP_SERVERS"]) == {
        MERGED_MCP_SERVER_NAME: f"{_MCP_GATEWAY}/v1/agent/mcp"
    }
    assert env["AGENT_MCP_TOKEN"] == "mcp-token"
    assert "mcp-token" not in " ".join(argv)


@pytest.mark.parametrize("runtime", [CodexRuntime, KiloRuntime])
def test_codex_and_kilo_carry_one_relay_and_a_separate_mcp_token(runtime):
    """The resident invocation gets the merged relay and its own MCP token."""
    agent = runtime()
    settings = {
        "workdir": "/w",
        "model": "glm-5.1",
        "model_base_url": connection_url(agent.name),
        "credential": "inference-token",
        "mcp_config": RuntimeMCPConfig(
            server_ids=("github", "docs"),
            base_url=_MCP_GATEWAY,
            credential="mcp-token",
        ),
    }
    argv, env = agent.prepare_live(**settings)
    assert env["AGENT_MCP_TOKEN"] == "mcp-token"
    assert "mcp-token" not in " ".join(argv)
    if runtime is CodexRuntime:
        import tomllib

        config = tomllib.loads(next(arg for arg in argv if arg.startswith("mcp_servers =")))
        assert set(config["mcp_servers"]) == {"session"}
        assert config["mcp_servers"]["session"]["bearer_token_env_var"] == "AGENT_MCP_TOKEN"
        assert config["mcp_servers"]["session"]["url"] == _MCP_GATEWAY + "/v1/agent/mcp"
    else:
        assert json.loads(env["AGENT_MCP_SERVERS"]) == {"session": _MCP_GATEWAY + "/v1/agent/mcp"}


def test_a_wrapper_runtime_publishes_the_relay_urls_and_the_token_reference():
    """The Python half: address here, the dialect reference in the wrapper."""
    argv, env = OpencodeRuntime().prepare_live(
        workdir="/w",
        model="glm-5.1",
        model_base_url=connection_url("opencode"),
        credential="inference-credential",
        mcp_config=RuntimeMCPConfig(
            server_ids=("github", "docs"),
            base_url=f"{_MCP_GATEWAY}/v1",
            credential="mcp-token-must-not-leak",
        ),
    )
    assert json.loads(env["AGENT_MCP_SERVERS"]) == {
        MERGED_MCP_SERVER_NAME: f"{_MCP_GATEWAY}/v1/agent/mcp"
    }
    # The token travels in the environment the wrapper interpolates from, never
    # in argv, and never in the endpoint map that becomes a config file.
    assert env["AGENT_MCP_TOKEN"] == "mcp-token-must-not-leak"
    assert "mcp-token-must-not-leak" not in " ".join(argv)
    assert "mcp-token-must-not-leak" not in env["AGENT_MCP_SERVERS"]
    assert argv[0] == "http-agent-live-bridge"


def test_a_wrapper_runtime_refuses_connections_it_has_no_credential_for():
    """Referenced, not embedded, means a missing token is an empty bearer."""
    with pytest.raises(RuntimeMCPUnavailableError):
        OpencodeRuntime().prepare_live(
            workdir="/w",
            model="glm-5.1",
            model_base_url=connection_url("opencode"),
            credential="inference-credential",
            mcp_config=RuntimeMCPConfig(server_ids=("github",), base_url=_MCP_GATEWAY),
        )


def _prepare(runtime, **kwargs):
    return runtime.prepare_live(
        workdir="/w",
        model="glm-5.3",
        model_base_url=connection_url(runtime.name),
        credential="tok",
        **kwargs,
    )


def test_claude_code_puts_the_effort_on_the_argv():
    argv, _env = _prepare(ClaudeCodeRuntime(), reasoning_effort="max")

    assert argv[argv.index("--effort") + 1] == "max"


def test_a_level_the_cli_does_not_have_is_refused_not_passed_through():
    """Fail closed, and here that is load-bearing rather than tidy."""
    for level in ("ultra", "none", "minimal"):
        with pytest.raises(RuntimeEffortUnsupportedError):
            _prepare(ClaudeCodeRuntime(), reasoning_effort=level)


def test_codex_expresses_effort_as_a_config_override():
    """Verified against the pinned 0.145.0, not assumed — see the wire fixture."""
    argv, _env = _prepare(CodexRuntime(), reasoning_effort="high")

    at = argv.index('model_reasoning_effort="high"')
    assert argv[at - 1] == "-c"


def test_pi_needs_both_the_flag_and_the_provider_declaration():
    """`--thinking` alone is a no-op — verified against 0.73.1, not assumed."""
    argv, env = _prepare(PiRuntime(), reasoning_effort="low")

    assert argv[argv.index("--thinking") + 1] == "low"
    assert env["PI_GATEWAY_REASONING"] == "1"


def test_pi_does_not_offer_the_levels_that_do_not_survive():
    """`xhigh` reaches the wire as `high`, so offering it would be a lie."""
    for level in ("xhigh", "off"):
        with pytest.raises(RuntimeEffortUnsupportedError):
            _prepare(PiRuntime(), reasoning_effort=level)


def test_config_file_runtimes_carry_the_level_in_the_environment():
    """opencode and kilo have no flag for this; their wrapper's config does."""
    for runtime, var in (
        (OpencodeRuntime(), "OPENCODE_GATEWAY_REASONING_EFFORT"),
        (KiloRuntime(), "KILO_GATEWAY_REASONING_EFFORT"),
    ):
        argv, env = _prepare(runtime, reasoning_effort="high")
        assert env[var] == "high"
        # Nothing lands on the command line, so a wrapper that ignored the
        # variable would produce a turn with no effort rather than a broken one.
        assert not any("reasoning" in part.lower() for part in argv)

        _argv, auto_env = _prepare(runtime)
        assert var not in auto_env


def test_an_unknown_runtime_still_refuses_rather_than_ignores():
    class Newcomer(AgentRuntime):
        name = "newcomer"
        definition = RuntimeDefinition(name="newcomer")

    with pytest.raises(RuntimeEffortUnsupportedError):
        Newcomer()._check_effort("high")


#: Increasing effort, as both CLI vocabularies spell it. Not a platform scale —
#: nothing consults this at run time. It exists so the ordering contract on
#: `reasoning_efforts` is checked here rather than trusted.
_EFFORT_RANK = ("none", "minimal", "low", "medium", "high", "xhigh", "max")


def test_every_declaration_is_ordered_weakest_to_strongest():
    """The composer takes the last level as the deepest, so order is a contract."""
    for name, levels in runtime_reasoning_efforts().items():
        ranks = [_EFFORT_RANK.index(level) for level in levels]
        assert ranks == sorted(ranks), f"{name} declares {levels} out of order"
        assert len(set(ranks)) == len(ranks), f"{name} declares a level twice"
