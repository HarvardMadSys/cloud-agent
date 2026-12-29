"""Follows each request the member's loopback service sends, and records it as it ends.

Both services use it: the passthrough and the translator. :mod:`cloud_agent_shared.model_request`
says what a record holds. Standard library only, like everything in the helper zipapp.
"""

from __future__ import annotations

import re
import threading
import time
import zlib
from typing import TYPE_CHECKING, Any

from cloud_agent_shared.model_request import PROVIDER_ID, request_line

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_shared.model_request import Outcome

#: How much of an answer is searched for the provider's id of it.
_ID_BYTES = 4096
#: The first id in an answer names the answer: in a Messages, Responses and Chat Completions
#: answer alike, streamed or not. Quotes inside a text are escaped, so no text can hold a match.
_ANSWER_ID = re.compile(rb'"id"\s*:\s*"([A-Za-z0-9._:-]{1,200})"')
#: Where the content begins, whose own ids, such as a tool call's, are not the answer's.
_CONTENT = re.compile(rb'"(?:content|content_block|choices|delta|item|output)"\s*:')
#: The last events of a whole answer, in each protocol: nothing a CLI waits for follows one. A
#: text has neither a line break nor a bare quote of its own in JSON, so none can hold a match.
_FINAL_EVENT = re.compile(
    rb'\n(?:event: ?|data: ?\{"type": ?")(?:message_stop|response\.(?:completed|incomplete))\b'
    rb"|\ndata: ?\[DONE\]"
)
#: What says that a streamed answer is whole. One without it ended in an error, or too early,
#: however well its body ended. A Chat Completions ``finish_reason`` says so too, though the
#: usage and ``[DONE]`` come after it.
_LAST_EVENT = re.compile(_FINAL_EVENT.pattern + rb'|"finish_reason": ?"')
#: The events that end an answer in an error.
_ERROR_EVENT = re.compile(
    rb'\n(?:event: ?|data: ?\{"type": ?")(?:error|response\.failed)\b|\ndata: ?\{"error": ?\{'
)
#: Longer than any match of the three.
_LAST_EVENT_BYTES = 64
#: The response headers in which providers name a request, for a question to their support.
_REQUEST_ID_HEADERS = ("request-id", "x-request-id", "x-oai-request-id")


class RequestLog:
    """Numbers and writes the records of one service's requests. Thread-safe."""

    def __init__(
        self, *, mode: str, emit: Callable[[bytes], bool], flush: Callable[[], None] = lambda: None
    ) -> None:
        self._mode = mode
        self._emit = emit
        self._flush = flush
        self._lock = threading.Lock()
        self._ended = 0

    def begin(self, protocol: str, *, request_bytes: int) -> ModelRequest:
        """A request that is sent now."""
        return ModelRequest(self, protocol, request_bytes)

    def write(self, record: dict[str, Any]) -> None:
        """Number and emit one ended request's ``record``. A lost one keeps its number.

        It returns once the record is written, as far as ``flush`` waits: a service writes it
        before the end of the answer, which the CLI's turn may end at.
        """
        with self._lock:
            self._ended += 1
            queued = self._emit(request_line({"seq": self._ended, "mode": self._mode, **record}))
        if queued:
            self._flush()


class ModelRequest:
    """One request, from its send to its end. Used by the one thread that relays it."""

    def __init__(self, log: RequestLog, protocol: str, request_bytes: int) -> None:
        self._log = log
        self._protocol = protocol
        self._request_bytes = request_bytes
        self._started = time.monotonic()
        self._first_byte: float | None = None
        self._status: int | None = None
        self._encoding = ""
        self._start = b""
        self._response_bytes = 0
        self._tail = b"\n"
        self._stream = False
        self._last_event = False
        self._final_event = False
        self._error_event = False
        self._provider_request_id: str | None = None
        self._ended = False
        #: The model it names, once its body was read for that.
        self.model: str | None = None

    def answered(self, status: int, header: Callable[[str], str | None]) -> None:
        """The head of the provider's answer arrived; ``header`` reads one of its headers."""
        self._status = status
        self._encoding = (header("content-encoding") or "").strip().lower()
        kind = (header("content-type") or "").strip().lower()
        self._stream = kind.startswith("text/event-stream")
        for name in _REQUEST_ID_HEADERS:
            value = header(name)
            if value and PROVIDER_ID.fullmatch(value):
                self._provider_request_id = value
                return

    def received(self, data: bytes) -> None:
        """A piece of the answer's body arrived, as the provider sent it."""
        if not data:
            return
        if self._first_byte is None:
            self._first_byte = time.monotonic()
        self._response_bytes += len(data)
        recent = self._tail + data
        self._last_event = self._last_event or _LAST_EVENT.search(recent) is not None
        self._final_event = self._final_event or _FINAL_EVENT.search(recent) is not None
        if self._encoding in ("", "identity"):
            self._error_event = self._error_event or _ERROR_EVENT.search(recent) is not None
        self._tail = recent[-_LAST_EVENT_BYTES:]
        if len(self._start) < _ID_BYTES:
            self._start += data[: _ID_BYTES - len(self._start)]

    def end(self, outcome: Outcome) -> None:
        """Write the record. Only the first end counts."""
        if self._ended:
            return
        self._ended = True
        if outcome == "cancelled" and self._heard_out():
            outcome = "completed"
        if outcome == "completed" and not self._whole():
            outcome = "failed"
        # A CLI that left after it read the error did not give the request up.
        if self._error_event and self._blank_line_ends():
            outcome = "failed"
        self._log.write(
            {
                "protocol": self._protocol,
                "model": self.model,
                "outcome": outcome,
                "status_code": self._status,
                "duration_ms": self._since_start(time.monotonic()),
                "first_byte_ms": (
                    None if self._first_byte is None else self._since_start(self._first_byte)
                ),
                "request_bytes": self._request_bytes,
                "response_bytes": self._response_bytes,
                "response_id": self._response_id(),
                "provider_request_id": self._provider_request_id,
            }
        )

    @property
    def answer_over(self) -> bool:
        """Whether a CLI that has read this far needs no end of the body to take the answer."""
        ended = self._final_event or self._error_event
        return self._stream and ended and self._blank_line_ends()

    def _blank_line_ends(self) -> bool:
        return self._tail.endswith((b"\n\n", b"\n\r\n"))

    def _heard_out(self) -> bool:
        """Whether the CLI left only after the last event, ahead of the end of the body."""
        return self._last_event and self._blank_line_ends()

    def _whole(self) -> bool:
        """Whether an answer whose body has ended is one; a compressed stream is taken for it."""
        if self._status is None or self._status >= 300:
            return False
        readable = self._encoding in ("", "identity")
        return self._last_event or not (self._stream and readable)

    def _since_start(self, moment: float) -> int:
        return round((moment - self._started) * 1000)

    def _response_id(self) -> str | None:
        """The provider's id of its answer; an error has none."""
        if self._status is None or self._status >= 300:
            return None
        start = decoded_start(self._start, self._encoding, _ID_BYTES)
        content = _CONTENT.search(start)
        found = _ANSWER_ID.search(start, 0, content.start() if content else len(start))
        return found[1].decode() if found else None


def decoded_start(data: bytes, encoding: str, limit: int) -> bytes:
    """The readable text of a body's first bytes, at most ``limit``; empty when unreadable."""
    if encoding not in {"gzip", "x-gzip", "deflate"}:
        return data[:limit]
    try:
        # 32 more than the window's size reads the header of gzip and of zlib alike.
        return zlib.decompressobj(zlib.MAX_WBITS | 32).decompress(data, limit)
    except zlib.error:
        return b""
