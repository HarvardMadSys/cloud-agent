"""Regression coverage for bounded, visibly incomplete event payloads."""

import copy
import json
import pickle

import pytest

from cloud_agent.schemas import WorkerEventRequest
from cloud_agent.storage._sql.events import payload_json
from cloud_agent_host.runtimes import ClaudeCodeRuntime, NormalizedEvent
from cloud_agent_shared.event_payloads import (
    EncodedEventPayload,
    bound_event_payload,
    encode_event_payload,
)

_LIMIT = 256 * 1024


def _size(payload):
    return len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


@pytest.mark.parametrize("boundary", ["runtime", "api"])
@pytest.mark.parametrize(
    "content", ["a" * (2 * _LIMIT), '界😀\n"\\' * _LIMIT], ids=["ascii", "unicode-escapes"]
)
def test_large_payloads_are_bounded_in_json_bytes_and_keep_identity(boundary, content):
    original = {
        "tool_use_id": "tool-1",
        "content": content,
        "usage_id": "msg-1",
        "usage_scope": "attempt",
        "usage": {"input_tokens": 123, "output_tokens": 45},
        "is_error": False,
    }
    if boundary == "runtime":
        payload = NormalizedEvent("tool_result", original).payload
    else:
        payload = WorkerEventRequest(event_type="tool_result", payload=original).payload
    assert _size(payload) <= _LIMIT
    assert payload["truncated"] is True
    assert payload["original_payload_bytes"] == _size(original)
    assert "truncated" in payload["content"]
    assert payload["tool_use_id"] == original["tool_use_id"]
    assert payload["usage"] == original["usage"]
    assert payload["usage_id"] == original["usage_id"]
    assert payload["usage_scope"] == original["usage_scope"]
    assert payload["is_error"] is False
    assert original["content"] == content  # Do not alter the native record.


def test_payload_at_the_byte_limit_is_preserved_exactly():
    payload = {"text": ""}
    payload["text"] = "a" * (_LIMIT - _size(payload))
    assert _size(payload) == _LIMIT
    assert NormalizedEvent("message", payload).payload == payload


def test_large_nested_tool_input_and_combined_fields_are_bounded():
    payload = {
        "id": "tool-1",
        "name": "MCP",
        "input": {"images": [{"data": "x" * _LIMIT}] * 3},
        "content": "y" * _LIMIT,
    }
    bounded = NormalizedEvent("tool_use", payload).payload
    assert _size(bounded) <= _LIMIT
    assert bounded["truncated"] is True
    assert bounded["id"] == "tool-1"
    assert bounded["name"] == "MCP"


def test_oversized_keys_and_many_small_fields_cannot_bypass_the_limit():
    payload = {f"field-{index}": index for index in range(30_000)}
    payload["x" * _LIMIT] = "large key"
    bounded = WorkerEventRequest(event_type="raw", payload=payload).payload
    assert _size(bounded) <= _LIMIT
    assert bounded["truncated"] is True


def test_rechecking_a_bounded_payload_does_not_truncate_or_annotate_again():
    bounded = NormalizedEvent("message", {"text": "x" * (2 * _LIMIT)}).payload
    validated = WorkerEventRequest(event_type="message", payload=bounded).payload
    assert validated == bounded


def test_long_claude_answer_below_limit_remains_complete():
    text = "repository detail\n" * 500
    event = ClaudeCodeRuntime().parse_event(
        json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}})
    )
    assert event.payload["text"] == text
    assert "truncated" not in event.payload


#: ``cat /proc/self/cmdline`` and an emoji cut in half, as tool output carries
#: them: Postgres stores neither a NUL nor a surrogate, and UTF-8 has no surrogate.
_UNSTORABLE = "cat\x00/proc/self/cmdline\x00 \ud83d"
_STORED = "cat\ufffd/proc/self/cmdline\ufffd \ufffd"


@pytest.mark.parametrize("boundary", ["runtime", "api"])
def test_text_postgres_cannot_store_is_replaced_rather_than_refused(boundary):
    original = {
        "tool_use_id": "toolu_1",
        "content": _UNSTORABLE,
        "input": {"file_path\x00": ["/workspace/\udcff.txt"]},
    }
    if boundary == "runtime":
        payload = NormalizedEvent("tool_result", original).payload
    else:
        payload = WorkerEventRequest(event_type="tool_result", payload=original).payload
    assert payload == {
        "tool_use_id": "toolu_1",
        "content": _STORED,
        "input": {"file_path\ufffd": ["/workspace/\ufffd.txt"]},
    }
    assert _size(payload) > 0
    assert original["content"] == _UNSTORABLE  # Do not alter the native record.


def test_a_claude_tool_result_cut_inside_a_surrogate_pair_is_still_an_event():
    line = json.dumps(
        {
            "type": "user",
            "message": {
                "content": [
                    {"type": "tool_result", "tool_use_id": "toolu_1", "content": _UNSTORABLE}
                ]
            },
        }
    )
    event = ClaudeCodeRuntime().parse_event(line)
    assert event is not None
    assert event.payload["content"] == _STORED


#: What a request's payload can hold, each case through the path it takes:
#: nothing to replace, something to replace, and too large.
_REQUEST_PAYLOADS = {
    "ascii": {"text": "fix the flaky test", "usage": {"input_tokens": 3}, "is_error": False},
    "unicode": {"text": "界😀 — naïve", "input": {"name": "Edit", "lines": [1, 2.5, None]}},
    "nul": {"content": _UNSTORABLE, "input": {"file_path\x00": ["/workspace/\udcff.txt"]}},
    "escaped-backslash": {"text": "a literal \\u0000 is six characters, not a NUL"},
    "oversized-ascii": {"text": "a" * (2 * _LIMIT), "id": "tool-1"},
    "oversized-unicode-nul": {"content": "界\x00" * _LIMIT, "tool_use_id": "toolu_1"},
}


@pytest.mark.parametrize("payload", _REQUEST_PAYLOADS.values(), ids=_REQUEST_PAYLOADS.keys())
def test_a_request_payload_is_bounded_as_before_and_encoded_once(payload):
    """The control plane keeps what the bound keeps, and stores the text it measured."""
    original = copy.deepcopy(payload)

    encoded = encode_event_payload(payload)
    validated = WorkerEventRequest(event_type="tool_result", payload=payload).payload

    assert encoded == bound_event_payload(original)
    assert json.loads(encoded.json) == encoded
    assert len(encoded.json.encode("utf-8")) <= _LIMIT
    assert payload == original  # Do not alter the native record.
    assert isinstance(validated, EncodedEventPayload) and validated == encoded
    assert payload_json(validated) is validated.json, "the store writes the request's own text"


def test_an_encoded_payload_cannot_change_under_its_text():
    """The store writes the text, so the mapping it was taken from stays as it was."""
    encoded = encode_event_payload({"text": "kept"})
    changes = (
        lambda: encoded.__setitem__("text", "changed"),
        lambda: encoded.__delitem__("text"),
        lambda: encoded.__ior__({"text": "changed"}),
        lambda: encoded.update(text="changed"),
        lambda: encoded.pop("text"),
        lambda: encoded.setdefault("other", 1),
        encoded.popitem,
        encoded.clear,
    )
    for change in changes:
        with pytest.raises(TypeError, match="read-only"):
            change()

    assert encoded == {"text": "kept"} and json.loads(encoded.json) == encoded
    for copied in (copy.copy(encoded), copy.deepcopy(encoded), pickle.loads(pickle.dumps(encoded))):
        assert type(copied) is EncodedEventPayload
        assert copied == encoded and copied.json == encoded.json
