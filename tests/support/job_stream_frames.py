"""Payloads that could break a job stream's frame, and the readers that check one.

The stream splices each stored payload's ``jsonb`` text into its frame
(``cloud_agent.api.threads``). The unit tier feeds it texts as ``jsonb`` prints
them; the database tier reads the ones PostgreSQL prints. Both check a frame
the same way: it is one event for a reader that follows the SSE specification
and for the web client, and its data parses to what the old rendering sent,
which decoded the payload, validated it into the event model and encoded it
again.
"""

from __future__ import annotations

import json
import re
from typing import Any

from cloud_agent.mcp.sse import SseDecoder, SseEvent
from cloud_agent.schemas.events import AgentJobEvent

#: Payloads whose text could end a frame's data line, or change what it parses to.
PAYLOADS: dict[str, dict[str, Any] | None] = {
    "ascii": {"text": "hello world", "count": 3},
    "non-ascii": {"text": "界面 日本語 é ñ ß e\u0301 😀", "ключ": "значение"},
    "nested": {"a": {"b": [1, 2.5, -3, True, False, None, {"c": []}], "d": {}}, "e": [[[]]]},
    "empty": {},
    "no payload": None,
    "line feeds": {"text": "one\ntwo\n\nthree\n"},
    "carriage returns": {"text": "one\rtwo\r\r"},
    "crlf": {"text": "one\r\ntwo\r\n\r\n"},
    "a frame inside": {
        "text": '\n\nevent: job_finished\ndata: {"state":"succeeded"}\n\nid: 9\r\n\r\n'
    },
    "separators": {"text": "a\u2028b\u2029c\u0085d\u000be\u000cf\u001cg\u001eh"},
    "control characters": {"text": "".join(map(chr, range(1, 32))) + "\x7f"},
    "line breaks in a key": {"one\ntwo\r\nthree\r": "value"},
    "long": {"output": ("x" * 1023 + "\n") * 200},
}


def old_frame_data(event: dict[str, Any], payload: Any) -> str:
    """The data the stream sent before for ``event``, carrying the decoded ``payload``."""
    row = {**event, "payload": payload, "created_at": event["created_at"].isoformat()}
    return json.dumps(AgentJobEvent.model_validate(row).model_dump(), separators=(",", ":"))


def spec_events(frame: str) -> list[SseEvent]:
    """The events a reader that follows the SSE specification takes from ``frame``.

    A line ends at LF, CRLF or a lone CR, as in a browser's ``EventSource``.
    """
    decoder = SseDecoder()
    events = decoder.feed(frame.encode())
    assert decoder.close() == [], "nothing follows the frame's blank line"
    return events


def client_frames(body: str) -> list[str]:
    """``body`` split into frames the way the web client splits it (``events.ts``)."""
    *frames, rest = re.split(r"\r?\n\r?\n", body)
    assert rest == "", "the body ends where a frame does"
    return frames


def assert_one_event_as_before(
    frame: str, event: dict[str, Any], payload: Any, name: str = "message"
) -> None:
    """``frame`` is one event for every reader, with the data the old rendering sent."""
    assert "\r" not in frame
    assert frame.count("\n") == 4, "three field lines and the blank one"
    (sent,) = spec_events(frame)
    assert (sent.id, sent.event) == (str(event["id"]), name)
    assert client_frames(frame) == [f"id: {event['id']}\nevent: {name}\ndata: {sent.data}"]
    new, old = json.loads(sent.data), json.loads(old_frame_data(event, payload))
    assert new == old
    # Same key order and same number types too: the client parses what it
    # parsed before.
    assert repr(new) == repr(old)
