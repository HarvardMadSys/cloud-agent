"""A replayed conversation on Chat Completions: no entry of it can block the chat."""

from __future__ import annotations

import base64
import json
from typing import Any

import pytest

from cloud_agent_shared.protocol_compat.gate import CompatRejected, prepare

_PNG = "data:image/png;base64,iVBORw0KGgo="
_IMAGE = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBO"}}
_PDF_DATA = base64.b64encode(b"%PDF-1.4 opaque").decode()
_PDF = {
    "type": "document",
    "source": {"type": "base64", "media_type": "application/pdf", "data": _PDF_DATA},
}


def _said(role: str, text: str) -> dict[str, Any]:
    kind = "output_text" if role == "assistant" else "input_text"
    return {"type": "message", "role": role, "content": [{"type": kind, "text": text}]}


def _responses(*items: dict[str, Any]) -> list[dict[str, Any]]:
    body = {
        "model": "m",
        "tools": [{"type": "function", "name": "sh", "parameters": {}}],
        "input": [_said("user", "before"), *items, _said("user", "after")],
    }
    messages = prepare("responses", body, "m").chat["messages"]
    assert messages[0] == {"role": "user", "content": "before"}
    assert messages[-1] == {"role": "user", "content": "after"}
    _assert_calls_are_answered(messages)
    return messages[1:-1]


def _messages(*between: dict[str, Any]) -> list[dict[str, Any]]:
    body = {
        "model": "m",
        "max_tokens": 9,
        "messages": [
            {"role": "user", "content": "before"},
            *between,
            {"role": "user", "content": "after"},
        ],
    }
    messages = prepare("anthropic_messages", body, "m").chat["messages"]
    assert messages[0] == {"role": "user", "content": "before"}
    assert messages[-1] == {"role": "user", "content": "after"}
    _assert_calls_are_answered(messages)
    return messages[1:-1]


def _tool_result(*blocks: Any) -> str:
    """What the model gets for one tool call that returned ``blocks``."""
    call = {"type": "tool_use", "id": "t1", "name": "Read", "input": {}}
    result = {"type": "tool_result", "tool_use_id": "t1", "content": list(blocks)}
    carried = _messages(
        {"role": "assistant", "content": [call]}, {"role": "user", "content": [result]}
    )
    return carried[1]["content"]


def _assert_calls_are_answered(messages: list[dict[str, Any]]) -> None:
    """As strict providers check it: each call has one answer, right after its message."""
    waiting: list[str] = []
    for message in messages:
        if message["role"] == "tool":
            waiting.remove(message["tool_call_id"])
            continue
        assert not waiting
        waiting = [call["id"] for call in message.get("tool_calls") or []]
    assert not waiting


# -- Codex -----------------------------------------------------------------------------


def test_a_custom_tool_call_becomes_a_function_call():
    patch = "*** Begin Patch\n*** Add File: ä.txt\n+hello\n*** End Patch"
    call, output = _responses(
        {"type": "custom_tool_call", "call_id": "c1", "name": "apply_patch", "input": patch},
        {"type": "custom_tool_call_output", "call_id": "c1", "output": "Done!"},
    )
    function = call["tool_calls"][0]["function"]
    assert function["name"] == "apply_patch"
    assert json.loads(function["arguments"]) == {"input": patch}
    assert output == {"role": "tool", "tool_call_id": "c1", "content": "Done!"}


def test_every_output_of_one_custom_call_reaches_the_model_as_one_answer():
    call = {"type": "custom_tool_call", "call_id": "c1", "name": "exec", "input": "notify(1)"}
    _call, output = _responses(
        call,
        {"type": "custom_tool_call_output", "call_id": "c1", "output": "halfway"},
        {
            "type": "custom_tool_call_output",
            "call_id": "c1",
            "output": [{"type": "input_text", "text": "done"}],
        },
    )
    assert output["content"] == "halfway\ndone"


def test_a_call_id_that_a_model_uses_again_keeps_each_output_with_its_call():
    def round_trip(output: str) -> list[dict[str, Any]]:
        call = {"type": "function_call", "call_id": "call_0", "name": "sh", "arguments": "{}"}
        return [call, {"type": "function_call_output", "call_id": "call_0", "output": output}]

    carried = _responses(*round_trip("one"), *round_trip("two"))
    assert [m.get("content") for m in carried] == [None, "one", None, "two"]


def test_a_local_shell_call_becomes_a_function_call():
    call, output = _responses(
        {
            "type": "local_shell_call",
            "call_id": "c1",
            "status": "completed",
            "action": {"type": "exec", "command": ["ls", "-l"]},
        },
        {"type": "function_call_output", "call_id": "c1", "output": "a.txt"},
    )
    assert json.loads(call["tool_calls"][0]["function"]["arguments"]) == {"command": ["ls", "-l"]}
    assert output["content"] == "a.txt"


def test_what_only_the_earlier_provider_can_use_is_left_out():
    call = {"type": "function_call", "call_id": "c1", "name": "sh", "arguments": "{}"}
    output = {"type": "function_call_output", "call_id": "c1", "output": "ok"}
    wrong = {}
    for item in [
        {"type": "web_search_call", "id": "w", "action": {"type": "search", "query": "OPAQUE"}},
        {"type": "image_generation_call", "id": "i", "status": "completed", "result": "OPAQUE"},
        {"type": "tool_search_call", "execution": "server", "arguments": {"query": "OPAQUE"}},
        {"type": "tool_search_output", "execution": "server", "status": "done", "tools": []},
        {"type": "additional_tools", "role": "developer", "tools": [{"name": "OPAQUE"}]},
        {"type": "configuration_update", "reasoning": {"effort": "OPAQUE"}},
        {"type": "compaction_trigger"},
        {"type": "reasoning", "encrypted_content": "OPAQUE", "summary": []},
        {"type": "ghost_snapshot", "ghost_commit": "OPAQUE"},
        {"type": "some_future_item", "data": "OPAQUE"},
    ]:
        # Between a call and its output too, where any message would part the two.
        carried = _responses(item, call, item, output, _said("assistant", "found it"))
        roles = [message["role"] for message in carried]
        if roles != ["assistant", "tool", "assistant"] or "OPAQUE" in json.dumps(carried):
            wrong[item["type"]] = carried
    assert not wrong


_OFFERED = {"type": "additional_tools", "role": "developer", "tools": [{"name": "exec"}]}


def test_tools_that_only_the_conversation_names_are_refused_not_lost():
    """Codex's form for some models: without them the agent could not run a command."""
    body = {"model": "m", "input": [_OFFERED, _said("user", "go")]}
    with pytest.raises(CompatRejected, match="connection that offers the Responses API"):
        prepare("responses", body, "m")


def test_a_summary_of_a_conversation_that_once_named_tools_is_written():
    """Codex asks for it with an empty list of tools."""
    body = {"model": "m", "tools": [], "input": [_OFFERED, _said("user", "summarize")]}
    prepared = prepare("responses", body, "m")
    assert prepared.chat["messages"] == [{"role": "user", "content": "summarize"}]
    assert prepared.left_out == frozenset()


def test_a_request_to_compact_is_refused():
    body = {"model": "m", "input": [_said("user", "go"), {"type": "compaction_trigger"}]}
    with pytest.raises(CompatRejected, match="cannot compact"):
        prepare("responses", body, "m")


def test_only_an_entry_of_an_unknown_kind_is_reported():
    known = {"type": "web_search_call", "id": "w"}
    items = [known, {"type": "future item\n!"}, {"type": "other"}, _said("user", "go")]
    prepared = prepare("responses", {"model": "m", "input": items}, "m")
    assert prepared.left_out == {"futureitem", "other"}

    thinking = {"type": "thinking", "thinking": "t", "signature": "s"}
    announced = {"type": "tool_addition", "tool": {"type": "tool_definition"}}
    messages = [
        {"role": "user", "content": "go"},
        {"role": "assistant", "content": [thinking, {"type": "future_block"}, _text("ok")]},
        {"role": "system", "content": [announced, _text("be brief")]},
        {"role": "user", "content": "on"},
    ]
    body = {"model": "m", "max_tokens": 9, "messages": messages}
    assert prepare("anthropic_messages", body, "m").left_out == {"future_block", "tool_addition"}


@pytest.mark.parametrize("kind", ["compaction", "context_compaction"])
def test_a_summary_only_its_provider_can_read_is_said_to_be_missing(kind):
    (note,) = _responses({"type": kind, "encrypted_content": "OPAQUE"})
    assert note["role"] == "user"
    assert "summarized by another model provider" in note["content"]
    assert "OPAQUE" not in note["content"]


def test_a_message_between_agents_keeps_its_text():
    (message,) = _responses(
        {
            "type": "agent_message",
            "author": "/root/tester",
            "recipient": "/root",
            "content": [
                {"type": "input_text", "text": "all pass"},
                {"type": "encrypted_content", "encrypted_content": "OPAQUE"},
            ],
        }
    )
    text = json.dumps(message)
    assert "/root/tester" in text and "all pass" in text
    assert "encrypted text was left out" in text and "OPAQUE" not in text


def test_a_part_without_a_chat_form_is_named_in_its_place():
    call = {"type": "function_call", "call_id": "c1", "name": "sh", "arguments": "{}"}
    wrong = []
    for part, note in [
        ({"type": "input_file", "filename": "a.pdf", "file_data": "OPAQUE"}, 'A file "a.pdf"'),
        ({"type": "input_audio", "audio_url": "OPAQUE"}, "A sound recording"),
        ({"type": "input_image", "file_id": "OPAQUE"}, "An image"),
        ({"type": "future_part", "data": "OPAQUE"}, "Content of the kind 'future_part'"),
    ]:
        output = {"type": "function_call_output", "call_id": "c1", "output": [part]}
        said, _call, answer = _responses({**_said("user", ""), "content": [part]}, call, output)
        wrong += [
            (note, content)
            for content in (said["content"], answer["content"])
            if not content.startswith(f"[{note} was left out here") or "OPAQUE" in content
        ]
    assert not wrong


# -- Claude Code -----------------------------------------------------------------------


def test_a_pdf_a_tool_returned_becomes_a_note_that_says_how_to_read_it():
    content = _tool_result({"type": "text", "text": "PDF file read: a.pdf"}, _PDF)
    assert content.startswith("PDF file read: a.pdf\n[A PDF was left out here")
    assert "extract its text with a tool" in content
    assert _PDF_DATA not in content


def test_a_pdf_in_a_message_leaves_the_words_beside_it():
    pdf = {**_PDF, "title": "paper.pdf"}
    words = {"type": "text", "text": "what does it say?"}
    (message,) = _messages({"role": "user", "content": [pdf, words]})
    assert message["content"].startswith('[A PDF "paper.pdf" was left out here')
    assert message["content"].endswith("what does it say?")


def test_a_document_of_text_and_search_results_keep_their_text():
    plain = {
        "type": "document",
        "title": "notes",
        "source": {"type": "text", "media_type": "text/plain", "data": "line ä"},
    }
    nested = {"type": "document", "source": {"type": "content", "content": [_text("inner")]}}
    found = {
        "type": "search_result",
        "title": "Docs",
        "source": "https://docs.example/a",
        "content": [_text("snippet")],
    }
    assert _tool_result(plain, nested, found, {"type": "tool_reference", "tool_name": "mcp_x"}) == (
        "notes\nline ä\ninner\nDocs https://docs.example/a\nsnippet\nTool found: mcp_x"
    )


def _text(text: str) -> dict[str, Any]:
    return {"type": "text", "text": text}


def test_an_image_inside_a_document_is_sent_as_an_image():
    document = {"type": "document", "source": {"type": "content", "content": [_IMAGE]}}
    (message,) = _messages({"role": "user", "content": [_text("see"), document]})
    assert [part["type"] for part in message["content"]] == ["text", "image_url"]


def test_a_block_without_a_chat_form_is_named_in_its_place():
    wrong = []
    for block, note in [
        ({"type": "image", "source": {"type": "file", "file_id": "OPAQUE"}}, "An image"),
        ({"type": "document", "source": {"type": "file", "file_id": "OPAQUE"}}, "A document"),
        ({"type": "document", "source": {"type": "url", "url": "https://x/OPAQUE"}}, "A PDF"),
        ({"type": "document"}, "A document"),
        ({"type": "container_upload", "file_id": "OPAQUE"}, "A file"),
        ({"type": "future_block", "data": "OPAQUE"}, "Content of the kind 'future_block'"),
    ]:
        (message,) = _messages({"role": "user", "content": [block]})
        wrong += [
            (block, content)
            for content in (message["content"], _tool_result(block))
            if f"{note} was left out here" not in content or "OPAQUE" in content
        ]
    assert not wrong


def test_an_answer_keeps_its_text_and_calls_beside_what_has_no_chat_form():
    call = {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}
    result = {"type": "tool_result", "tool_use_id": "t1", "content": "a"}
    wrong = {}
    for block in [
        {"type": "server_tool_use", "id": "s", "name": "web_search", "input": {"query": "OPAQUE"}},
        {"type": "web_search_tool_result", "tool_use_id": "s", "content": [{"url": "OPAQUE"}]},
        {"type": "web_fetch_tool_result", "tool_use_id": "s", "content": {"url": "OPAQUE"}},
        {"type": "advisor_tool_result", "tool_use_id": "s", "content": {"text": "OPAQUE"}},
        {"type": "mcp_tool_use", "id": "s", "name": "OPAQUE", "input": {}},
        {"type": "mcp_tool_result", "tool_use_id": "s", "content": "OPAQUE"},
        {"type": "thinking", "thinking": "OPAQUE", "signature": "s"},
        {"type": "redacted_thinking", "data": "OPAQUE"},
        {"type": "fallback", "from": {"model": "OPAQUE"}, "to": {"model": "b"}},
        {"type": "compaction", "content": None, "encrypted_content": "OPAQUE"},
        {"type": "future_block", "data": "OPAQUE"},
    ]:
        answer, output = _messages(
            {"role": "assistant", "content": [block]},
            {"role": "assistant", "content": [block, _text("I looked"), call]},
            {"role": "user", "content": [result]},
        )
        kept = (answer["content"], output["content"]) == ("I looked", "a")
        if not kept or "OPAQUE" in json.dumps(answer):
            wrong[block["type"]] = (answer, output)
    assert not wrong


@pytest.mark.parametrize(
    "block",
    [{"type": "compaction", "content": "so far"}, {"type": "connector_text", "text": "so far"}],
    ids=lambda block: block["type"],
)
def test_text_under_another_name_stays_in_the_answer(block):
    (answer,) = _messages({"role": "assistant", "content": [block, _text("next")]})
    assert answer["content"] == "so far\n\nnext"


def test_tools_announced_inside_a_system_message_are_left_out():
    announced = {"type": "tool_addition", "tool": {"type": "tool_reference", "name": "OPAQUE"}}
    carried = _messages(
        {"role": "assistant", "content": "ok"},
        {"role": "system", "content": [announced, _text("be brief")]},
        {"role": "assistant", "content": "yes"},
    )
    assert "be brief" in json.dumps(carried) and "OPAQUE" not in json.dumps(carried)
