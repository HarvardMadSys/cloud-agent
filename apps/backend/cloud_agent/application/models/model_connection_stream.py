"""What a connection check reads off the wire, whatever the protocol."""

from __future__ import annotations

import codecs
import contextlib
import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import httpx

from cloud_agent.outbound.http_body import iter_response_bytes

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

#: What one streamed answer may total before the check gives up on it.
MAX_STREAM_BYTES = 512 * 1024


class CheckStop(Exception):
    """The check ended early, for the category named."""

    def __init__(
        self,
        category: str,
        *,
        http_status: int | None = None,
        retry_after: float | None = None,
        wants_reasoning: bool = False,
    ) -> None:
        """Carry the category, the upstream's status and any ``Retry-After`` it sent.

        ``wants_reasoning`` is for a refusal that asks for the model's earlier reasoning.
        """
        super().__init__(category)
        self.category = category
        self.http_status = http_status
        self.retry_after = retry_after
        self.wants_reasoning = wants_reasoning


@dataclass
class StreamedCall:
    """One streamed tool call, assembled from its fragments."""

    call_id: str = ""
    name: str = ""
    arguments: str = ""


@dataclass
class StreamedTurn:
    """What one streamed answer carried, and how it ended."""

    events: int = 0
    text: str = ""
    #: What a Chat Completions answer called ``reasoning_content``.
    reasoning: str = ""
    #: By stream index (Chat) or in output order (Responses, Messages).
    calls: dict[int, StreamedCall] = field(default_factory=dict)
    #: Responses output items as sent, reasoning included, for the continuation.
    output: list[dict[str, Any]] = field(default_factory=list)
    #: The stream reached a successful end.
    finished: bool = False
    #: The stream said it failed, or stopped for a reason that is no finished answer.
    failed: bool = False


def event_items(payload: dict[str, Any], field_name: str) -> list[Any]:
    """``payload[field_name]`` as a list, refusing anything else that is set."""
    value = payload.get(field_name)
    if value is None:
        return []
    if not isinstance(value, list):
        raise CheckStop("invalid_response", http_status=200)
    return value


def require_event_stream(response: httpx.Response) -> None:
    """Refuse an answer that is no stream, before any of it is read."""
    if "text/event-stream" not in response.headers.get("content-type", ""):
        raise CheckStop("not_streaming", http_status=response.status_code)


async def answer_bytes(
    response: httpx.Response, *, observe: Callable[[bytes], None] | None = None
) -> AsyncIterator[bytes]:
    """The answer's bytes, bounded; ``observe`` is shown them before they are parsed."""
    total = 0
    async for chunk in iter_response_bytes(response):
        if observe is not None:
            observe(chunk)
        total += len(chunk)
        if total > MAX_STREAM_BYTES:
            raise CheckStop("too_large", http_status=response.status_code)
        yield chunk


async def read_out(chunks: AsyncIterator[bytes]) -> None:
    """Read the rest of an answer that is no use any more, for whoever observes it."""
    with contextlib.suppress(CheckStop, httpx.HTTPError, OSError):
        async for _chunk in chunks:
            pass


async def sse_events(
    response: httpx.Response, chunks: AsyncIterator[bytes]
) -> AsyncIterator[dict[str, Any] | None]:
    """Each JSON ``data:`` payload of a stream, ``None`` for ``[DONE]``."""
    #: The line that no newline has ended yet, in pieces. The provider chooses the lines, so each
    #: character is read once: the parser shares the event loop with every other request.
    begun: list[str] = []
    decoder = codecs.getincrementaldecoder("utf-8")("strict")
    async for chunk in chunks:
        *lines, rest = decoder.decode(chunk).split("\n")
        if lines:
            lines[0] = "".join([*begun, lines[0]])
            begun.clear()
        begun.append(rest)
        for line in map(str.strip, lines):
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                yield None
                continue
            try:
                payload = json.loads(data)
            except (ValueError, RecursionError):
                raise CheckStop("not_streaming", http_status=response.status_code) from None
            if isinstance(payload, dict):
                yield payload
    # A partial UTF-8 character at EOF is a broken stream too.
    decoder.decode(b"", final=True)
