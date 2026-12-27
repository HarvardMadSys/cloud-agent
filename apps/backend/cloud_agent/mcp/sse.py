"""Server-sent events, parsed the way the transport specification requires."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

#: The largest single event this reader will assemble, unless it is told otherwise.
MAX_EVENT_BYTES = 4 * 1024 * 1024

#: CRLF first, so that it is one terminator rather than a CR and an empty line.
_LINE_END = re.compile(rb"\r\n|\r|\n")

#: Bound the delay to signed 32-bit milliseconds.
_MAX_RETRY_MS = 2_147_483_647
_MAX_RETRY_DIGITS = 10


class SseError(ValueError):
    """Raised when a stream cannot be parsed or has grown past its bound."""


class SseTooLarge(SseError):
    """Raised for an event, a line or a chunk longer than this reader holds."""


@dataclass(frozen=True)
class SseEvent:
    """One dispatched server-sent event."""

    data: str = ""
    event: str = ""
    #: The stream's last event id, which for MCP is the resumption handle.
    id: str = ""
    #: Reconnection delay in milliseconds, when the server asked for one.
    retry: int | None = None

    def json(self) -> object:
        """Parse the event's data as JSON, which is what MCP carries."""
        import json

        try:
            return json.loads(self.data)
        except (json.JSONDecodeError, ValueError) as exc:
            raise SseError(f"this event's data is not JSON: {exc}") from exc
        except RecursionError as exc:
            raise SseError("this event's data nests deeper than this platform parses") from exc


@dataclass
class SseDecoder:
    """Incremental decoder: feed it bytes, receive whole events.

    Every byte is examined once: the search for a line's end resumes where the last
    chunk's stopped, since the server chooses both the line and the pieces.
    """

    #: For one event, and for one line: servers write each JSON-RPC message as a single ``data`` line.
    max_event_bytes: int = MAX_EVENT_BYTES
    _buffer: bytearray = field(default_factory=bytearray, init=False)
    #: Where the search for the next line terminator resumes in ``_buffer``.
    _scanned: int = field(default=0, init=False)
    _data: list[bytes] = field(default_factory=list, init=False)
    _data_bytes: int = field(default=0, init=False)
    _event: str = field(default="", init=False)
    _id: str = field(default="", init=False)
    #: The received sizes of the two fields above, kept so that bounding an
    #: event costs the same however many lines it has.
    _event_bytes: int = field(default=0, init=False)
    _id_bytes: int = field(default=0, init=False)
    _retry: int | None = field(default=None, init=False)

    def feed(self, chunk: bytes) -> list[SseEvent]:
        """Consume bytes, returning every event that completed."""
        if len(chunk) > self.max_event_bytes:
            raise SseTooLarge("an SSE chunk is larger than this relay will buffer")
        buffer = self._buffer
        buffer += chunk
        events: list[SseEvent] = []
        start = 0
        while True:
            terminator = _LINE_END.search(buffer, self._scanned)
            if terminator is None:
                self._scanned = len(buffer)
                break
            if terminator.group() == b"\r" and terminator.end() == len(buffer):
                # A CR at the very end may be the first half of a CRLF.
                self._scanned = terminator.start()
                break
            event = self._consume_line(bytes(buffer[start : terminator.start()]))
            start = self._scanned = terminator.end()
            if event is not None:
                events.append(event)
        if start:
            del buffer[:start]
            self._scanned -= start
        if len(buffer) > self.max_event_bytes:
            raise SseTooLarge("this stream has a line longer than the relay will buffer")
        return events

    def close(self) -> list[SseEvent]:
        """Flush a stream that ended without a final blank line."""
        events: list[SseEvent] = []
        if self._buffer:
            # A CR held back is a terminator after all.
            line = bytes(self._buffer).removesuffix(b"\r")
            self._buffer.clear()
            self._scanned = 0
            event = self._consume_line(line)
            if event is not None:
                events.append(event)
        if self._data:
            events.append(self._dispatch())
        return events

    def _consume_line(self, line: bytes) -> SseEvent | None:
        if len(line) > self.max_event_bytes:
            raise SseTooLarge("this stream has a line longer than the relay will buffer")
        if not line:
            return self._dispatch() if self._data or self._event or self._id else None
        if line.startswith(b":"):
            return None
        name, _, value = line.partition(b":")
        if value.startswith(b" "):
            value = value[1:]
        match name:
            case b"data":
                size = len(value) + 1
                self._check_event_size(data_bytes=self._data_bytes + size)
                self._data.append(value)
                self._data_bytes += size
            case b"event":
                self._check_event_size(event_bytes=len(value))
                self._event = _text(value)
                self._event_bytes = len(value)
            case b"id":
                # The specification ignores an id holding NUL.
                if b"\x00" not in value:
                    self._check_event_size(id_bytes=len(value))
                    self._id = _text(value)
                    self._id_bytes = len(value)
            case b"retry":
                self._apply_retry(value)
            case _:
                return None
        return None

    def _apply_retry(self, value: bytes) -> None:
        if value.isdigit():
            if len(value) > _MAX_RETRY_DIGITS:
                raise SseError("this stream has a retry delay beyond the relay limit")
            delay = int(value)
            if delay > _MAX_RETRY_MS:
                raise SseError("this stream has a retry delay beyond the relay limit")
            self._retry = delay

    def _check_event_size(
        self,
        *,
        data_bytes: int | None = None,
        event_bytes: int | None = None,
        id_bytes: int | None = None,
    ) -> None:
        size = self._data_bytes if data_bytes is None else data_bytes
        size += self._event_bytes if event_bytes is None else event_bytes
        size += self._id_bytes if id_bytes is None else id_bytes
        if size > self.max_event_bytes:
            raise SseTooLarge("an SSE event is larger than this relay will buffer")

    def _dispatch(self) -> SseEvent:
        event = SseEvent(
            data=_text(b"\n".join(self._data)),
            event=self._event,
            id=self._id,
            retry=self._retry,
        )
        self._data = []
        self._data_bytes = 0
        self._event = ""
        self._event_bytes = 0
        self._retry = None
        return event


def _text(value: bytes) -> str:
    return value.decode("utf-8", errors="replace")
