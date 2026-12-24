"""Reading a chat's transcript: thread, stats, event pages, and the SSE stream.

A frame's data is the event's JSON with the stored payload's text spliced in: every open stream
renders every frame, and a copy is cheaper than a parse and a dump. PostgreSQL prints a
``jsonb`` value on one line, with every control character escaped, so it cannot end the
``data:`` line; ``_sse_frame`` checks anyway, as it checks the stored event name.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from dataclasses import asdict
from typing import TYPE_CHECKING, Annotated, Any, Protocol, TypeVar

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import TypeAdapter

from cloud_agent.api._job_views import (
    _EVENT_PAGE_SIZE,
    _SAFE_EVENT_TYPE,
    _event_response,
    _iso,
)
from cloud_agent.api._owner_auth import (
    OWNER_STREAM_MAX_S,
    _require_owned_job,
    owner_stream_closes_at,
    owner_stream_guard,
    require_agent_owner,
)
from cloud_agent.api._revalidation import revalidated_json
from cloud_agent.api._stream_slots import STREAM_SLOTS
from cloud_agent.api._thread_history import message_response, thread_response
from cloud_agent.api.deps import get_job_event_signal, get_storage, require_store
from cloud_agent.api.errors import typed_error
from cloud_agent.domain.execution import TERMINAL_STATES
from cloud_agent.domain.thread_history import THREAD_DETAIL_CHARS, THREAD_PAGE_MAX, THREAD_PAGE_SIZE
from cloud_agent.logging_utils import get_logger
from cloud_agent.schemas.conversations import AgentThreadResponse, AgentThreadStatsResponse
from cloud_agent.schemas.events import (
    AgentJobEventsResponse,
    AgentThreadEvent,
    AgentThreadEventsResponse,
)
from cloud_agent.schemas.messages import AgentThreadMessageResponse
from cloud_agent.workers.job_event_signal import (  # noqa: TC001 — FastAPI resolves it.
    JobEventSignal,
)
from cloud_agent.workers.stop_notice import STOP_NOTICE, ProcessStopping
from cloud_agent_shared.event_payloads import flattened_event_payload
from cloud_agent_shared.storable_fields import BIGINT_MAX, DbBigint

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from cloud_agent.domain.execution import JobStreamState
    from cloud_agent.ports import ConversationQueries, ExecutionQueries


router = APIRouter(prefix="/v1/agent")

logger = get_logger("cloud_agent.api.routes")


class _ThreadsStorage(Protocol):
    """The two capabilities the reading surface reaches for."""

    conversation_queries: ConversationQueries
    execution_queries: ExecutionQueries


# ``no-transform`` stops CDNs from buffering to compress; ``X-Accel-Buffering: no`` stops nginx.
_SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}

#: How long a stream waits for its job's notification before it reads anyway.
_IDLE_READ_S = 15.0
#: The clock a stream reads on while nothing listens for job events.
_POLL_INTERVAL_S = 1.0
#: Two comment frames can be up to this plus ``_IDLE_READ_S`` apart. The web client gives up a
#: stream that delivers nothing for 45 s (``STREAM_IDLE_TIMEOUT_MS``), so keep that sum well
#: under it.
_KEEPALIVE_S = 15.0
#: After this many frames, or this many characters, a catch-up page lets the loop run other
#: work.
_FRAMES_PER_BATCH = 50
_CHARS_PER_BATCH = 1 << 20


class _Pace:
    """Returns a stream to the loop between batches of one page's frames."""

    __slots__ = ("chars", "frames")

    def __init__(self) -> None:
        self.frames = self.chars = 0

    async def sent(self, frame: str) -> None:
        """Count ``frame``, and let other tasks run once a batch is full."""
        self.frames += 1
        self.chars += len(frame)
        if self.frames >= _FRAMES_PER_BATCH or self.chars >= _CHARS_PER_BATCH:
            self.frames = self.chars = 0
            await asyncio.sleep(0)


def _payload_json(stored: str | None) -> str:
    """The stored payload's JSON text, as one line of frame data."""
    if stored is None:
        return "null"
    if "\n" in stored or "\r" in stored:
        # Unreachable for jsonb's text; encoded again, it is one line.
        return json.dumps(json.loads(stored, strict=False), separators=(",", ":"))
    return stored


def _sse_frame(event: dict[str, Any]) -> str:
    """Render one stored event as an SSE frame with a safe event name.

    The data is :class:`AgentJobEvent`'s JSON, field by field and in its order.
    """
    event_type = event["event_type"]
    # fullmatch, not match: `$` also matches before a trailing newline, which would split the
    # frame.
    name = event_type if _SAFE_EVENT_TYPE.fullmatch(event_type or "") else "malformed"
    payload = _payload_json(event["payload_json"])
    data = (
        f'{{"id":{event["id"]:d},"attempt_id":{event["attempt_id"]:d},"seq":{event["seq"]:d},'
        f'"event_type":{json.dumps(event_type)},"payload":{payload},'
        f'"created_at":{json.dumps(_iso(event["created_at"]))}}}'
    )
    return f"id: {event['id']:d}\nevent: {name}\ndata: {data}\n\n"


@router.get("/jobs/{job_id}/thread", response_model=AgentThreadResponse)
async def get_agent_thread(
    job_id: str,
    cursor: str | None = Query(None, max_length=512, description="Continue toward older history."),
    after: str | None = Query(
        None, max_length=512, description="Read newer history from sync_cursor."
    ),
    limit: int = Query(THREAD_PAGE_SIZE, ge=1, le=THREAD_PAGE_MAX),
    anchor: bool = Query(
        False, description="Start at the selected job instead of the newest turn."
    ),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _ThreadsStorage | None = Depends(get_storage),
) -> AgentThreadResponse:
    """Return a bounded recent history page; follow cursors for explicit backfill.

    Wide messages are explicit previews with a chunked detail endpoint.
    """
    job_store = require_store(store)
    try:
        thread = await job_store.conversation_queries.get_thread_for_job(
            job_id=job_id,
            user_id=user["user_id"],
            cursor=cursor,
            after=after,
            limit=limit,
            anchor=anchor,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if thread is None:
        raise typed_error(404, "not_found", f"No thread for {job_id}")
    return thread_response(thread)


@router.get(
    "/jobs/{job_id}/thread/messages/{message_id}", response_model=AgentThreadMessageResponse
)
async def get_agent_thread_message(
    job_id: str,
    message_id: int = Path(..., ge=1, le=2**63 - 1),
    offset: int = Query(0, ge=0, le=2**31 - 2),
    limit: int = Query(THREAD_DETAIL_CHARS, ge=1, le=THREAD_DETAIL_CHARS),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _ThreadsStorage | None = Depends(get_storage),
) -> AgentThreadMessageResponse:
    """Read one message in bounded Unicode-character chunks, scoped to its owner."""
    message = await require_store(store).conversation_queries.get_thread_message_chunk(
        job_id=job_id,
        user_id=user["user_id"],
        message_id=message_id,
        offset=offset,
        limit=limit,
    )
    if message is None:
        raise HTTPException(status_code=404, detail="Thread message not found")
    return message_response(message, offset)


@router.get("/jobs/{job_id}/thread/stats", response_model=AgentThreadStatsResponse)
async def get_agent_thread_stats(
    job_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _ThreadsStorage | None = Depends(get_storage),
) -> AgentThreadStatsResponse:
    """Summarize the thread containing a job: turns, timings, tokens.

    Measures the thread's runtime does not report come back ``null`` rather than zero.
    """
    job_store = require_store(store)
    result = await job_store.execution_queries.thread_stats(job_id=job_id, user_id=user["user_id"])
    if result is None:
        raise typed_error(404, "not_found", f"No thread for {job_id}")
    return AgentThreadStatsResponse(thread_id=result["thread_id"], **asdict(result["stats"]))


@router.get("/jobs/{job_id}/thread/events", response_model=AgentThreadEventsResponse)
async def list_agent_thread_events(
    request: Request,
    job_id: str,
    after: Annotated[
        DbBigint, Query(ge=0, description="Return events with a global id greater than this.")
    ] = 0,
    limit: int = Query(_EVENT_PAGE_SIZE, ge=1, le=1000),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _ThreadsStorage | None = Depends(get_storage),
) -> Response:
    """Page every turn's event log, with payloads and turn labels intact."""
    job_store = require_store(store)
    events = await job_store.execution_queries.list_thread_events_after(
        job_id=job_id, user_id=user["user_id"], after_id=after, limit=limit
    )
    if events is None:
        raise HTTPException(status_code=404, detail="job not found")
    page = AgentThreadEventsResponse(
        events=[
            AgentThreadEvent(
                id=event["id"],
                job_id=event["job_id"],
                turn_no=event.get("turn_no") or 1,
                attempt_id=event["attempt_id"],
                seq=event["seq"],
                event_type=event["event_type"],
                payload=event["payload"],
                created_at=_iso(event["created_at"]),
            )
            for event in events
        ],
        next_cursor=events[-1]["id"] if events else after,
    )
    return _events_page(request, _THREAD_EVENTS_PAGE, page)


@router.get("/jobs/{job_id}/events", response_model=AgentJobEventsResponse)
async def list_agent_job_events(
    request: Request,
    job_id: str,
    after: Annotated[
        DbBigint, Query(ge=0, description="Return events with a global id greater than this.")
    ] = 0,
    limit: int = Query(_EVENT_PAGE_SIZE, ge=1, le=1000),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _ThreadsStorage | None = Depends(get_storage),
) -> Response:
    """Page through a job's append-only event log (non-streaming)."""
    job_store = require_store(store)
    await _require_owned_job(job_store.conversation_queries, job_id, user)
    events = await job_store.execution_queries.list_events_after(
        job_id=job_id, after_id=after, limit=limit
    )
    page = AgentJobEventsResponse(
        events=[_event_response(event) for event in events],
        next_cursor=events[-1]["id"] if events else after,
    )
    return _events_page(request, _JOB_EVENTS_PAGE, page)


_Page = TypeVar("_Page", AgentThreadEventsResponse, AgentJobEventsResponse)
_THREAD_EVENTS_PAGE = TypeAdapter(AgentThreadEventsResponse)
_JOB_EVENTS_PAGE = TypeAdapter(AgentJobEventsResponse)


def _events_page(request: Request, adapter: TypeAdapter[_Page], page: _Page) -> Response:
    """``page`` encoded as FastAPI encodes a response model, its payloads flattened if need be.

    pydantic encodes at most 255 levels, and a payload stored before ``MAX_EVENT_PAYLOAD_DEPTH``
    applied may nest deeper.
    """
    try:
        content = adapter.dump_json(page, by_alias=True)
    # pydantic's serialization error is a ValueError.
    except ValueError:
        events = [
            event.model_copy(update={"payload": flattened_event_payload(event.payload)})
            if event.payload is not None
            else event
            for event in page.events
        ]
        content = adapter.dump_json(page.model_copy(update={"events": events}), by_alias=True)
    return revalidated_json(request, content)


async def _finished_job_frames(
    job_store: _ThreadsStorage,
    job_id: str,
    user_id: str,
    cursor: int,
    stream_state: JobStreamState,
) -> AsyncIterator[str]:
    """Drain a finished job's remaining events, however many pages, then announce its end."""
    while True:
        page = await job_store.execution_queries.job_stream_page(
            job_id=job_id, user_id=user_id, after_id=cursor, limit=_EVENT_PAGE_SIZE
        )
        tail = page[0] if page is not None else []
        if not tail:
            break
        pace = _Pace()
        for event in tail:
            cursor = event["id"]
            frame = _sse_frame(event)
            yield frame
            await pace.sent(frame)
    final = json.dumps(
        {
            "state": stream_state.state,
            "published_pr_url": stream_state.published_pr_url,
            "last_event_id": cursor,
        },
        separators=(",", ":"),
    )
    yield f"event: job_finished\ndata: {final}\n\n"


async def _await_next_read(
    signal: JobEventSignal | None, woken: asyncio.Event | None, remaining: float
) -> None:
    """Wait for the job's notification, or the poll clock, never past ``remaining``."""
    if signal is None or woken is None:
        await asyncio.sleep(min(_POLL_INTERVAL_S, remaining))
    else:
        await signal.wait(
            woken,
            min(_IDLE_READ_S if signal.listening else _POLL_INTERVAL_S, remaining),
        )


@router.get("/jobs/{job_id}/stream")
async def stream_agent_job_events(
    job_id: str,
    request: Request,
    last_event_id: str | None = Header(None, alias="Last-Event-ID"),
    after: Annotated[DbBigint, Query(ge=0)] = 0,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _ThreadsStorage | None = Depends(get_storage),
    signal: JobEventSignal | None = Depends(get_job_event_signal),
) -> StreamingResponse:
    """Stream a job's events as SSE, resumable via ``Last-Event-ID`` (or ``after``).

    A stream ends after at most ``OWNER_STREAM_MAX_S``, without ``job_finished`` if the job is
    still going; the client reconnects from its cursor. 429 when the account holds too many
    streams.
    """
    job_store = require_store(store)
    await _require_owned_job(job_store.conversation_queries, job_id, user)
    slot = STREAM_SLOTS.acquire(str(user["user_id"]))

    cursor = after
    if last_event_id:
        with contextlib.suppress(ValueError):
            # An id this server cannot have sent is ignored, as text is.
            if 0 <= (resumed := int(last_event_id)) <= BIGINT_MAX:
                cursor = resumed

    async def event_source() -> AsyncIterator[Any]:
        nonlocal cursor
        clock = asyncio.get_running_loop().time
        last_frame = clock()
        closes_at = owner_stream_closes_at(clock(), OWNER_STREAM_MAX_S)
        still_admitted = owner_stream_guard(request, str(user["user_id"]))
        # The notification only says when to read and the cursor says what, so a lost one costs
        # a delay, never an event. Subscribed before the first read: one that arrives while a
        # read is under way stays set.
        subscription = signal.subscribe(job_id) if signal is not None else contextlib.nullcontext()
        with subscription as woken:
            while True:
                if STOP_NOTICE.given or await request.is_disconnected() or clock() >= closes_at:
                    return
                if not await still_admitted():
                    return
                page = await job_store.execution_queries.job_stream_page(
                    job_id=job_id,
                    user_id=user["user_id"],
                    after_id=cursor,
                    limit=_EVENT_PAGE_SIZE,
                )
                if page is None:
                    return
                events, stream_state = page
                if events:
                    pace = _Pace()
                    for event in events:
                        cursor = event["id"]
                        frame = _sse_frame(event)
                        yield frame
                        await pace.sent(frame)
                    last_frame = clock()
                    if len(events) >= _EVENT_PAGE_SIZE:
                        # A full page: more may already be stored.
                        continue
                elif clock() - last_frame >= _KEEPALIVE_S:
                    yield ": keepalive\n\n"
                    last_frame = clock()

                if stream_state.state in TERMINAL_STATES:
                    async for frame in _finished_job_frames(
                        job_store, job_id, user["user_id"], cursor, stream_state
                    ):
                        yield frame
                    return

                try:
                    async with STOP_NOTICE.ends_wait():
                        await _await_next_read(signal, woken, closes_at - clock())
                except ProcessStopping:
                    return

    return StreamingResponse(
        slot.hold(event_source()),
        media_type="text/event-stream",
        headers=_SSE_HEADERS,
    )
