"""The record of one request to a model provider, as it is written and as it is read."""

from __future__ import annotations

import gzip
import json

from cloud_agent_host.loopback import model_request_log
from cloud_agent_host.loopback.model_request_log import RequestLog
from cloud_agent_shared.model_request import (
    MAX_REQUEST_LINE_BYTES,
    REQUEST_MARKER,
    read_model_request,
)


class _Log(RequestLog):
    def __init__(self) -> None:
        self.lines: list[str] = []
        super().__init__(mode="passthrough", emit=self._add)

    def _add(self, line: bytes) -> bool:
        self.lines.append(line.decode().rstrip("\n"))
        return True

    def read(self) -> list[dict]:
        return [read_model_request(line) for line in self.lines]


def test_a_request_is_told_from_its_send_to_its_end(monkeypatch):
    now = 100.0
    monkeypatch.setattr(model_request_log.time, "monotonic", lambda: now)
    log = _Log()
    request = log.begin("responses", request_bytes=321)
    request.model = "gpt-x"
    request.answered(200, {"x-request-id": "req_9"}.get)
    now = 100.25
    request.received(b'data: {"response":{"id":"resp_1","output":[]}}\n')
    request.received(b'data: {"item":{"id":"msg_2"}}\n')
    now = 101.5
    request.end("completed")
    request.end("failed")
    assert log.read() == [
        {
            "seq": 1,
            "mode": "passthrough",
            "protocol": "responses",
            "model": "gpt-x",
            "outcome": "completed",
            "status_code": 200,
            "duration_ms": 1500,
            "first_byte_ms": 250,
            "request_bytes": 321,
            "response_bytes": 77,
            "response_id": "resp_1",
            "provider_request_id": "req_9",
        }
    ]


def test_an_answer_is_whole_only_with_a_status_that_says_so():
    ends = [
        (200, "completed", "completed"),
        (429, "completed", "failed"),
        (302, "completed", "failed"),
        (None, "failed", "failed"),
        (200, "cancelled", "cancelled"),
    ]
    log = _Log()
    for status, outcome, _expected in ends:
        request = log.begin("responses", request_bytes=1)
        if status is not None:
            request.answered(status, {}.get)
        request.end(outcome)
    assert [(one["status_code"], one["outcome"], one["first_byte_ms"]) for one in log.read()] == [
        (status, expected, None) for status, _outcome, expected in ends
    ]


def test_the_answers_own_id_is_read_from_its_start():
    answers = [
        (200, "", b'{"id": "chatcmpl-1"}', "chatcmpl-1"),
        (200, "gzip", gzip.compress(b'{"id":"msg_1"}', mtime=0), "msg_1"),
        (200, "gzip", b"not gzip", None),
        (200, "br", b"\x00\x01", None),
        # Text that quotes an id is escaped in JSON, so it is not taken for one.
        (200, "", json.dumps({"text": '"id":"said"'}).encode(), None),
        # A tool call's id is its own.
        (200, "", b'{"choices":[{"message":{"tool_calls":[{"id":"call_1"}]}}],"id":"late"}', None),
        (200, "", b" " * 5000 + b'{"id":"late"}', None),
        (400, "", b'{"id":"err_1"}', None),
    ]
    read = []
    for status, encoding, body, _expected in answers:
        log = _Log()
        request = log.begin("chat_completions", request_bytes=1)
        request.answered(status, {"content-encoding": encoding}.get)
        for index in range(0, len(body), 7):
            request.received(body[index : index + 7])
        request.end("completed")
        read.append((status, encoding, body, log.read()[0]["response_id"]))
    assert read == answers


def test_a_header_that_is_no_plain_id_is_left_out():
    log = _Log()
    request = log.begin("responses", request_bytes=1)
    request.answered(200, {"request-id": "a secret, perhaps", "x-request-id": "req_1"}.get)
    request.end("completed")
    assert log.read()[0]["provider_request_id"] == "req_1"


def test_requests_are_numbered_in_the_order_they_end():
    log = _Log()
    first, second = (log.begin("responses", request_bytes=size) for size in (1, 2))
    second.end("failed")
    first.end("failed")
    assert [(one["seq"], one["request_bytes"]) for one in log.read()] == [(1, 2), (2, 1)]


def test_a_record_with_a_wrong_field_is_no_record():
    wrong = [
        {"v": 2},
        {"seq": 0},
        {"seq": True},
        {"duration_ms": -1},
        {"duration_ms": 1.5},
        {"duration_ms": 2**60},
        {"outcome": "fine"},
        {"protocol": "smtp"},
        {"mode": ["passthrough"]},
        {"model": "m" * 5000},
        {"status_code": 7},
        {"response_id": "an id with spaces"},
    ]
    log = _Log()
    log.begin("responses", request_bytes=1).end("failed")
    record = json.loads(log.lines[0][len(REQUEST_MARKER) :])

    def read(**changes):
        return read_model_request(REQUEST_MARKER + json.dumps({**record, **changes}))

    assert read() is not None
    assert read(more=1) == log.read()[0]
    assert [changes for changes in wrong if read(**changes) is not None] == []


def test_other_lines_are_no_record():
    lines = ["", "error", REQUEST_MARKER, REQUEST_MARKER + "[]", REQUEST_MARKER + "[" * 4000]
    assert [line for line in lines if read_model_request(line) is not None] == []
    assert max(map(len, lines)) <= MAX_REQUEST_LINE_BYTES


def test_a_cli_that_leaves_after_the_last_event_has_its_whole_answer():
    outcomes = {
        b'event: message_stop\ndata: {"type":"message_stop"}\n\n': "completed",
        b"data: {}\n\nevent: response.completed\ndata: {}\n\n": "completed",
        b"data: {}\r\n\r\ndata: [DONE]\r\n\r\n": "completed",
        # Its last event is still on the way.
        b"event: response.completed\ndata: {": "cancelled",
        b"event: message_start\ndata: {}\n\n": "cancelled",
        b'data: {"text":"\\nevent: message_stop\\n"}\n\n': "cancelled",
    }
    read = {}
    for body in outcomes:
        log = _Log()
        request = log.begin("responses", request_bytes=1)
        request.answered(200, {}.get)
        for index in range(0, len(body), 5):
            request.received(body[index : index + 5])
        request.end("cancelled")
        read[body] = log.read()[0]["outcome"]
    assert read == outcomes


def test_a_stream_is_whole_only_with_its_last_event():
    outcomes = {
        b"event: message_start\ndata: {}\n\nevent: message_stop\ndata: {}\n\n": "completed",
        b'data: {"type":"response.completed","response":{}}\n\n': "completed",
        # Cut at the length asked for, and whole all the same.
        b"event: response.incomplete\ndata: {}\n\n": "completed",
        b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n': "completed",
        b"data: [DONE]\n\n": "completed",
        b'event: error\ndata: {"error":{"type":"overloaded_error"}}\n\n': "failed",
        b"event: response.failed\ndata: {}\n\n": "failed",
        b'data: {"choices":[{"delta":{"content":"a"},"finish_reason":null}]}\n\n': "failed",
        b'data: {"text":"\\"finish_reason\\":\\"stop\\""}\n\n': "failed",
    }
    read = {}
    for body in outcomes:
        log = _Log()
        for encoding in ("", "gzip"):
            request = log.begin("responses", request_bytes=1)
            sent = {
                "content-type": "text/event-stream; charset=utf-8",
                "content-encoding": encoding,
            }
            request.answered(200, sent.get)
            for index in range(0, len(body), 5):
                request.received(body[index : index + 5])
            request.end("completed")
        read[body] = [one["outcome"] for one in log.read()]
    # What a compressed stream says is not read.
    assert read == {body: [outcome, "completed"] for body, outcome in outcomes.items()}
