"""What the runtimes record for the Context events, from their pinned stream shapes."""

from __future__ import annotations

import json

from tests.unit.test_live_sessions import _LiveProcess, _protocol_context, _turn_lines

from cloud_agent_host.cli_events.normalized_event import TEXT_LIMITS, cut_once_masked
from cloud_agent_host.cli_events.reply_preview import ReplyPreview
from cloud_agent_host.drivers import TurnInput
from cloud_agent_host.runtimes import ClaudeCodeRuntime, KiloRuntime, OpencodeRuntime, PiRuntime
from cloud_agent_host.runtimes.live import driver_for
from cloud_agent_shared.secret_redaction import SecretRedactor


def _claude_user(content, **extra):
    return json.dumps({"type": "user", "message": {"role": "user", "content": content}, **extra})


def test_claude_text_the_cli_added_is_an_injection_and_a_replay_is_not():
    runtime = ClaudeCodeRuntime()
    assert runtime.parse_event(_claude_user("my own words", isReplay=True)) is None
    event = runtime.parse_event(
        _claude_user([{"type": "text", "text": "Base directory for this skill: ..."}], isMeta=True)
    )
    assert event is not None and event.event_type == "lifecycle"
    assert event.payload == {
        "phase": "context_injection",
        "source": "claude_user_line",
        "label": "isMeta",
        "text": "Base directory for this skill: ...",
        "chars": 34,
    }
    long = runtime.parse_event(_claude_user("x" * 5000, parent_tool_use_id="toolu_task"))
    assert long is not None
    # The runner cuts the text once it is masked.
    assert long.payload[TEXT_LIMITS] == {"text": 4000}
    assert long.payload["chars"] == 5000
    assert cut_once_masked(long.payload, SecretRedactor({}))["text"] == "x" * 4000
    assert long.payload["truncated"] is True
    # A delegated agent's line keeps its owner, so it is not the conversation's.
    assert long.payload["parent_tool_use_id"] == "toolu_task"


def test_claude_tool_results_stay_tool_results():
    event = ClaudeCodeRuntime().parse_event(
        _claude_user([{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}])
    )
    assert event is not None and event.event_type == "tool_result"


def test_pi_extension_message_is_an_injection():
    [event] = PiRuntime().parse_events(
        json.dumps(
            {
                "type": "message_end",
                "message": {
                    "role": "custom",
                    "customType": "rules",
                    "content": [{"type": "text", "text": "Follow the repo rules."}],
                    "display": False,
                },
            }
        )
    )
    assert event.event_type == "lifecycle"
    assert event.payload == {
        "phase": "context_injection",
        "source": "pi_custom_message",
        "label": "rules",
        "text": "Follow the repo rules.",
        "chars": 22,
    }


def _bridge_turn(tmp_path, runtime, **turn_input):
    process = _LiveProcess()
    context, _ = _protocol_context(process, tmp_path)
    process.feed = _turn_lines({"bridge": "ready", "session_id": "session-a"})
    session = driver_for(runtime()).launch_live(context)
    session.ensure_started(model="deepseek-v4-flash", reasoning_effort=None)
    turn = session.start_turn(TurnInput(prompt="go", model="deepseek-v4-flash", **turn_input))
    return process, turn, json.loads(process.sent[-1])["id"]


def _event(turn_id, kind, properties):
    return {
        "bridge": "event",
        "turn_id": turn_id,
        "event": {"type": kind, "properties": properties},
    }


def test_a_synthetic_user_part_is_one_injection_and_never_the_answer(tmp_path):
    process, turn, turn_id = _bridge_turn(tmp_path, OpencodeRuntime)

    def part(part_id, message_id, text, **extra):
        return _event(
            turn_id,
            "message.part.updated",
            {
                "part": {
                    "id": part_id,
                    "messageID": message_id,
                    "type": "text",
                    "text": text,
                    **extra,
                }
            },
        )

    process.feed = _turn_lines(
        # The part arrives before its message says whose it is.
        part("syn", "u1", "Summarize the task tool output above.", synthetic=True),
        _event(turn_id, "message.updated", {"info": {"id": "u1", "role": "user"}}),
        part("syn", "u1", "Summarize the task tool output above.", synthetic=True),
        _event(turn_id, "message.updated", {"info": {"id": "a1", "role": "assistant"}}),
        part("ans", "a1", "done"),
        {"bridge": "settled", "turn_id": turn_id, "status": "completed"},
    )
    events = list(turn.iter_events())
    injections = [e for e in events if e.payload.get("phase") == "context_injection"]
    assert [e.payload["source"] for e in injections] == ["server_synthetic_part"]
    assert injections[0].payload["chars"] == len("Summarize the task tool output above.")
    assert turn.wait().final_output == "done"


def test_a_delta_costs_no_look_at_the_answer_before_it(tmp_path, monkeypatch):
    """Only a text that came whole, or before its message's role, is compared as a whole."""
    process, turn, turn_id = _bridge_turn(tmp_path, OpencodeRuntime)
    compared: list[str] = []
    grow_to = ReplyPreview.grow_to

    def counted(preview, preview_id, text):
        compared.append(text)
        return grow_to(preview, preview_id, text)

    monkeypatch.setattr(ReplyPreview, "grow_to", counted)
    # Every piece is due at once.
    monkeypatch.setattr(ReplyPreview, "INTERVAL_S", 0.0)

    def delta(text):
        fields = {"partID": "ans", "messageID": "a1", "field": "text", "delta": text}
        return _event(turn_id, "message.part.delta", fields)

    def whole(text):
        part = {"id": "ans", "messageID": "a1", "type": "text", "text": text}
        return _event(turn_id, "message.part.updated", {"part": part})

    process.feed = _turn_lines(
        whole(""),
        delta("Early, "),
        _event(turn_id, "message.updated", {"info": {"id": "a1", "role": "assistant"}}),
        *[delta("word ")] * 50,
        whole("Another"),
        *[delta(" word")] * 50,
        {"bridge": "settled", "turn_id": turn_id, "status": "completed"},
    )
    shown = ""
    for event in turn.iter_events():
        if event.payload.get("protocol") == "reply-preview":
            shown = (
                event.payload["delta"]
                if event.payload.get("reset")
                else (shown + event.payload["delta"])
            )

    assert compared == ["Early, word ", "Another"]
    assert shown == turn.wait().final_output == "Another" + " word" * 50


def test_a_synthetic_assistant_part_is_never_previewed_as_the_answer(tmp_path):
    """Kilo 7.4.17 writes its "Initializing snapshot…" spinner into the assistant's message."""
    process, turn, turn_id = _bridge_turn(tmp_path, KiloRuntime)

    def part(part_id, text, **extra):
        return _event(
            turn_id,
            "message.part.updated",
            {"part": {"id": part_id, "messageID": "a1", "type": "text", "text": text, **extra}},
        )

    progress = {"synthetic": True, "metadata": {"kilocode.lifecycle": "transient"}}
    process.feed = _turn_lines(
        _event(turn_id, "message.updated", {"info": {"id": "a1", "role": "assistant"}}),
        part("spin", "⠋ Initializing snapshot…", **progress),
        part("spin", "⠙ Initializing snapshot…", **progress),
        # A synthetic part written token by token is not previewed either.
        part("spin-2", "", **progress),
        _event(
            turn_id,
            "message.part.delta",
            {"partID": "spin-2", "messageID": "a1", "field": "text", "delta": "⠹ Initializing"},
        ),
        _event(
            turn_id,
            "message.part.removed",
            {"sessionID": "session-a", "messageID": "a1", "partID": "spin"},
        ),
        part("ans", "pong", time={"start": 1, "end": 2}),
        {"bridge": "settled", "turn_id": turn_id, "status": "completed"},
    )
    events = list(turn.iter_events())
    previews = [e.payload for e in events if e.payload.get("protocol") == "reply-preview"]
    assert previews and {p["preview_id"] for p in previews} == {"ans"}
    assert not any("Initializing snapshot" in json.dumps(p) for p in previews)
    messages = [e.payload for e in events if e.event_type == "message"]
    assert [(m["text"], m["preview_id"]) for m in messages] == [("pong", "ans")]
    assert turn.wait().final_output == "pong"


def test_a_pruned_tool_output_is_a_prune_once_and_not_a_new_result(tmp_path):
    process, turn, turn_id = _bridge_turn(tmp_path, OpencodeRuntime)

    def tool(state):
        return _event(
            turn_id,
            "message.part.updated",
            {"part": {"id": "p1", "callID": "c1", "type": "tool", "tool": "bash", "state": state}},
        )

    done = {"status": "completed", "input": {"cmd": "ls"}, "output": "x" * 300}
    pruned = {**done, "time": {"start": 1, "end": 2, "compacted": 3}}
    process.feed = _turn_lines(
        tool({"status": "running", "input": {"cmd": "ls"}}),
        tool(done),
        tool(pruned),
        tool(pruned),
        {"bridge": "settled", "turn_id": turn_id, "status": "completed"},
    )
    events = list(turn.iter_events())
    assert sum(1 for e in events if e.event_type == "tool_result") == 1
    prunes = [e.payload for e in events if e.payload.get("phase") == "context_prune"]
    assert prunes == [
        {
            "phase": "context_prune",
            "source": "opencode_prune",
            "tool": "bash",
            "call_id": "c1",
            "chars": 300,
        }
    ]


def test_claude_blocks_carry_how_long_they_streamed_and_subagents_do_not(monkeypatch):
    from cloud_agent_host.runtimes.claude import adapter as claude_module

    clock = iter([100.0, 102.5, 200.0])
    monkeypatch.setattr(claude_module.time, "monotonic", lambda: next(clock))
    runtime = ClaudeCodeRuntime()

    def stream(kind: str, **extra) -> str:
        return json.dumps({"type": "stream_event", "event": {"type": kind, **extra}})

    def assistant(**extra) -> str:
        message = {"id": "msg_1", "content": [{"type": "text", "text": "hi"}]}
        return json.dumps({"type": "assistant", "message": message, **extra})

    runtime.parse_event(stream("content_block_start", index=0, content_block={"type": "text"}))
    event = runtime.parse_event(assistant())
    assert event is not None and event.payload["block_ms"] == 2500
    # Without a block start of its own, nothing is guessed.
    assert "block_ms" not in runtime.parse_event(assistant()).payload
    runtime.parse_event(stream("content_block_start", index=1, content_block={"type": "text"}))
    child = runtime.parse_event(assistant(parent_tool_use_id="toolu_task"))
    assert "block_ms" not in child.payload
