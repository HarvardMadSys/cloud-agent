"""A payload nested deeper than Python's recursion limit is reported, and stored shallow.

A tool's input is the model's to shape, so a host is handed values nested as
deep as a JSON parser reads. Every walk over a payload keeps its own stack: the
sandbox manager normalizes such an event, the runner redacts and uploads it,
and the control plane stores it. What is stored nests no deeper than
``MAX_EVENT_PAYLOAD_DEPTH``. A deeper value is kept as its JSON text, as an
oversized one is, so the pages a thread is read from can still serialize it.
That text is made only from a payload that has already been redacted: the
runner flattens in ``_event_json`` after ``append_event`` redacts, the control
plane in ``encode_event_payload``. Each is encoded once when nothing needs
replacing or flattening, and exactly as before when something does.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from tests.unit.test_event_sender import _control, _Plane

from cloud_agent.schemas import WorkerEventRequest
from cloud_agent_host import control_plane_client
from cloud_agent_host.runtimes import ClaudeCodeRuntime, NormalizedEvent
from cloud_agent_shared.event_payloads import (
    FLATTENING_NOTICE,
    MAX_EVENT_PAYLOAD_BYTES,
    MAX_EVENT_PAYLOAD_DEPTH,
    NUMBER_NOTICE,
    encode_event_payload,
    flattened_event_payload,
)
from cloud_agent_shared.secret_redaction import SecretRedactor
from cloud_agent_shared.storable_text import storable_json

#: Far past the 1,000 frames Python allows, and well within what ``json`` reads.
_DEEP = 3000


def _nested(levels: int, leaf: Any = "leaf") -> Any:
    """``leaf`` inside ``levels`` arrays."""
    value = leaf
    for _ in range(levels):
        value = [value]
    return value


def _depth(value: Any) -> int:
    """How many levels of objects and arrays ``value`` nests, counted without recursing."""
    deepest, pending = 0, [(value, 1)]
    while pending:
        item, level = pending.pop()
        if isinstance(item, dict | list):
            deepest = max(deepest, level)
            children = item.values() if isinstance(item, dict) else item
            pending.extend((child, level + 1) for child in children)
    return deepest


def _cut(payload: dict[str, Any], key: str = "input") -> Any:
    """What the deepest array kept under ``key`` holds: the preview, once flattened."""
    node = payload[key]
    for _ in range(MAX_EVENT_PAYLOAD_DEPTH - 2):
        node = node[0]
    return node[0]


def test_a_payload_within_the_depth_is_kept_as_it_is():
    # The payload is the first level, so its input may nest one less.
    payload = {"tool_use_id": "toolu_1", "input": _nested(MAX_EVENT_PAYLOAD_DEPTH - 1)}

    assert _depth(payload) == MAX_EVENT_PAYLOAD_DEPTH
    assert flattened_event_payload(payload) is payload
    assert encode_event_payload(payload) == payload


def test_a_value_past_the_depth_becomes_its_json_text_and_nothing_else_changes():
    chain: Any = {"leaf": '界 "quoted" \\ end'}
    for level in range(100):
        chain = {"level": level, "next": chain, "items": [level, "x"]}
    payload = {"tool_use_id": "toolu_1", "name": "Write", "input": chain}
    sent = json.dumps(payload)

    flattened = flattened_event_payload(payload)

    assert json.dumps(payload) == sent, "the reported payload is not changed in place"
    assert _depth(flattened) == MAX_EVENT_PAYLOAD_DEPTH
    node, original = flattened["input"], payload["input"]
    # The input is the second level: its chain is kept down to the deepest one.
    for _ in range(MAX_EVENT_PAYLOAD_DEPTH - 2):
        assert (node["level"], node["items"]) == (original["level"], original["items"])
        node, original = node["next"], original["next"]
    assert node["level"] == original["level"]
    # One level deeper, each array and object is text: the items here, and
    # the rest of the chain, which reads back as it was sent.
    assert node["items"] == f"{json.dumps(original['items'])}{FLATTENING_NOTICE}"
    text = node["next"].removesuffix(FLATTENING_NOTICE)
    assert node["next"].endswith(FLATTENING_NOTICE)
    assert json.loads(text) == original["next"]
    assert flattened["tool_use_id"] == "toolu_1"


def test_a_claude_tool_input_nested_past_the_recursion_limit_is_an_event():
    """The sandbox manager failed the turn here: ``maximum recursion depth exceeded``."""
    line = json.dumps(
        {
            "type": "assistant",
            "message": {
                "id": "msg_1",
                "content": [
                    {"type": "tool_use", "id": "toolu_1", "name": "X", "input": _nested(_DEEP)}
                ],
            },
        }
    )

    event = ClaudeCodeRuntime().parse_event(line)

    assert event is not None
    assert event.event_type == "tool_use"
    # Nothing is flattened before the runner has redacted it.
    assert _depth(event.payload) == _DEEP + 1


def test_a_runner_normalizes_a_payload_nested_past_the_recursion_limit():
    """Codex's events are normalized by the runner, which failed the turn here."""
    event = NormalizedEvent("tool_use", {"tool_use_id": "call_1", "input": _nested(_DEEP)})

    assert _depth(event.payload) == _DEEP + 1


def test_an_upload_carries_a_deep_payload_flattened():
    """``_event_json`` failed the append, and with it the turn."""
    body = json.loads(control_plane_client._event_json("tool_use", {"input": _nested(_DEEP)}, 7))

    assert (body["event_type"], body["event_seq"]) == ("tool_use", 7)
    assert _depth(body["payload"]) == MAX_EVENT_PAYLOAD_DEPTH
    rest = _nested(_DEEP - MAX_EVENT_PAYLOAD_DEPTH + 1)
    assert _cut(body["payload"]) == json.dumps(rest) + FLATTENING_NOTICE


@pytest.mark.parametrize("boundary", ["upload", "request"])
def test_what_is_stored_nests_no_deeper_and_stays_within_the_size_bound(boundary):
    # Each quote and backslash doubles when the JSON text is quoted again, so
    # a payload just inside the size bound is over it once flattened.
    leaf = '"\\' * (MAX_EVENT_PAYLOAD_BYTES // 6)
    payload = {"tool_use_id": "toolu_1", "input": _nested(MAX_EVENT_PAYLOAD_DEPTH + 5, leaf)}
    assert len(json.dumps(payload).encode()) < MAX_EVENT_PAYLOAD_BYTES

    if boundary == "upload":
        sent = json.loads(control_plane_client._event_json("tool_use", payload, 1))["payload"]
        stored = WorkerEventRequest(event_type="tool_use", payload=sent).payload
    else:
        stored = WorkerEventRequest(event_type="tool_use", payload=payload).payload

    assert len(stored.json.encode("utf-8")) <= MAX_EVENT_PAYLOAD_BYTES
    assert stored["truncated"] is True
    assert stored["tool_use_id"] == "toolu_1"
    assert _depth(stored) <= MAX_EVENT_PAYLOAD_DEPTH


def test_the_control_plane_flattens_what_a_worker_sent_unflattened():
    stored = WorkerEventRequest(event_type="tool_use", payload={"input": _nested(_DEEP)}).payload

    assert _depth(stored) == MAX_EVENT_PAYLOAD_DEPTH
    assert json.loads(stored.json) == stored
    rest = _nested(_DEEP - MAX_EVENT_PAYLOAD_DEPTH + 1)
    assert _cut(stored) == json.dumps(rest) + FLATTENING_NOTICE


#: A secret, and a part of it that the upload must not hold in any form.
_SECRET = 'pa"ss\\word-7f3k9q2x'
_CORE = "7f3k9q2x"


def _chain_to(levels: int, last_key: str, value: Any) -> Any:
    """``value`` under ``last_key``, inside ``levels`` objects in all."""
    chain = {last_key: value}
    for _ in range(levels - 1):
        chain = {"k": chain}
    return chain


@pytest.mark.parametrize(
    ("field", "last_key"),
    [("input", "options"), ("meta", "trace_id")],
    ids=["in-a-tool-input", "under-an-identifiers-key"],
)
def test_a_secret_nested_past_the_depth_is_masked_before_its_preview_is_made(field, last_key):
    """The preview is made from the redacted payload, wherever the secret lay in it."""
    secret_bearing = {"note": f"token {_SECRET}", "argv": ["--password", _SECRET]}
    # The payload is the first level, so the object under ``last_key`` is the
    # first level past the depth, and its ``argv`` the second.
    payload = {field: _chain_to(MAX_EVENT_PAYLOAD_DEPTH - 1, last_key, secret_bearing)}
    assert _depth(payload) == MAX_EVENT_PAYLOAD_DEPTH + 2
    plane = _Plane()
    control = _control(plane)
    control._secret_values = {"TOKEN": _SECRET}
    control._redactor = SecretRedactor(control._secret_values)
    try:
        control.append_event(NormalizedEvent("tool_use", payload))
        control.flush()
    finally:
        control.close()

    (event,) = plane.events()
    assert _CORE not in json.dumps(event)
    assert _depth(event["payload"]) == MAX_EVENT_PAYLOAD_DEPTH
    node = event["payload"][field]
    while "k" in node:
        node = node["k"]
    preview = node[last_key]
    assert preview.endswith(FLATTENING_NOTICE)
    assert json.loads(preview.removesuffix(FLATTENING_NOTICE)) == {
        "note": "token [secret:TOKEN]",
        "argv": ["--password", "[secret:TOKEN]"],
    }


#: Payloads on each side of every shortcut the encoders take: none to replace,
#: something to replace, nesting at and past the bound in a short and a long
#: text, and brackets that are only text.
_ENCODED_ONCE = {
    "plain": {"text": "plain", "n": 1.5, "ok": True, "none": None, "list": [1, "two"]},
    "nul": {"text": "a\x00b", "key\x00": 1},
    "surrogate": {"text": "half \ud800 a pair"},
    "nul-written-out": {"text": "\\u0000 as written"},
    "brackets-in-text": {"text": "{[" * 100},
    "wide": {"items": [{"i": i, "tags": ["a", {"b": None}]} for i in range(200)]},
    "at-the-bound": {"input": _nested(MAX_EVENT_PAYLOAD_DEPTH - 1)},
    "past-the-bound": {"input": _nested(MAX_EVENT_PAYLOAD_DEPTH)},
    "past-the-bound-in-a-long-text": {"pad": "x" * 600, "input": _nested(MAX_EVENT_PAYLOAD_DEPTH)},
    "past-the-recursion-limit": {"input": _nested(_DEEP, "\x00")},
}


@pytest.mark.parametrize("name", list(_ENCODED_ONCE))
def test_an_upload_is_encoded_exactly_as_when_every_event_was_copied(name):
    payload = _ENCODED_ONCE[name]
    before = json.dumps(
        storable_json(
            {"event_type": "tool_use", "payload": flattened_event_payload(payload), "event_seq": 3}
        ),
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")

    assert control_plane_client._event_json("tool_use", payload, 3) == before


def test_a_value_that_is_not_json_still_fails_its_append():
    with pytest.raises(TypeError):
        control_plane_client._event_json("tool_use", {"value": object()}, 3)


def test_a_number_json_cannot_write_is_uploaded_as_a_notice():
    """A CLI line can hold NaN and infinity, which failed the append."""
    line = '{"a": NaN, "b": [Infinity, -Infinity, 1e999], "c": "NaN\\u0000", "d": 1.5}'
    payload = {"input": json.loads(line), "deep": _nested(MAX_EVENT_PAYLOAD_DEPTH, float("nan"))}

    body = json.loads(control_plane_client._event_json("tool_use", payload, 3))

    assert body["event_seq"] == 3
    sent = body["payload"]
    assert sent["input"] == {
        "a": NUMBER_NOTICE,
        "b": [NUMBER_NOTICE] * 3,
        "c": "NaN\ufffd",
        "d": 1.5,
    }
    assert _cut(sent, "deep") == "[NaN]" + FLATTENING_NOTICE


@pytest.mark.parametrize("name", list(_ENCODED_ONCE))
def test_a_stored_payload_is_encoded_exactly_as_when_every_one_was_flattened_first(name):
    """``encode_event_payload`` flattened every payload before encoding it."""
    reported = json.dumps(_ENCODED_ONCE[name])

    stored = encode_event_payload(json.loads(reported))
    before = encode_event_payload(flattened_event_payload(json.loads(reported)))
    assert (stored, stored.json) == (before, before.json)
