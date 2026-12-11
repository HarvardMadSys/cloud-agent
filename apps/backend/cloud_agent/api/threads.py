"""Reading a chat's transcript: thread, stats, event pages, and the SSE stream.

The event log is append-only and the stream resumable — a client reconnects
with ``Last-Event-ID`` and continues from the global cursor — so the SSE
constants travel with the writer that uses them. ``_sse_frame`` validates the
stored event name before it reaches an ``event:`` field: the column admits any
non-empty text, and no row, whichever writer stored it, may inject frames into
an owner's stream.

A frame's data is the event's JSON with the stored payload's text spliced in,
never decoded and encoded again: every open stream renders every frame, and a
64 KB payload then costs a copy rather than a parse, a validation and a dump.
That text is what PostgreSQL prints for the ``jsonb`` value, which is how
asyncpg hands the column over, and it is one line: a string escapes its line
feeds, carriage returns and every other control character, and only ``", "``
and ``": "`` separate tokens. It can neither end the ``data:`` line nor start
a field of its own. ``_sse_frame`` checks anyway, as it checks the name.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from dataclasses import asdict
from typing import TYPE_CHECKING, Any, Protocol, TypeVar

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
    _owned_job,
    _require_owned_job,
    owner_stream_closes_at,
    owner_stream_guard,
    require_agent_owner,
)
from cloud_agent.api._stream_slots import STREAM_SLOTS
from cloud_agent.api._thread_history import message_response, thread_response
from cloud_agent.api.deps import get_job_event_signal, get_storage, require_store
from cloud_agent.api.errors import typed_error
from cloud_agent.domain.execution import TERMINAL_STATES
from cloud_agent.domain.thread_history import THREAD_DETAIL_CHARS, THREAD_PAGE_MAX, THREAD_PAGE_SIZE
from cloud_agent.logging_utils import get_logger
from cloud_agent.schemas import (
    AgentJobEventsResponse,
    AgentThreadEvent,
    AgentThreadEventsResponse,
    AgentThreadMessageResponse,
    AgentThreadResponse,
    AgentThreadStatsResponse,
)
from cloud_agent.workers.job_event_signal import (  # noqa: TC001 — FastAPI resolves it.
    JobEventSignal,
)
from cloud_agent_shared.event_payloads import flattened_event_payload

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from cloud_agent.domain.execution import JobStreamState
    from cloud_agent.ports import ConversationQueries, ExecutionQueries


router = APIRouter(prefix="/v1/agent")

#: The moved handlers keep logging under the aggregator's logger name: the
#: deployment's log pipeline selects on ``cloud_agent.api.routes``, and a
#: relocation must not move this module's records to a logger nobody watches.
logger = get_logger("cloud_agent.api.routes")


class _ThreadsStorage(Protocol):
    """The two capabilities the reading surface reaches for."""

    conversation_queries: ConversationQueries
    execution_queries: ExecutionQueries


def _require_store(store: _ThreadsStorage | None) -> _ThreadsStorage:
    """Return the store or fail with a clear 503 when the DB is absent."""
    return require_store(store)


# Same anti-buffering headers the completions SSE path uses: `no-transform`
# stops intermediary CDNs from buffering to compress, `X-Accel-Buffering: no`
# disables nginx buffering.
_SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}


#: How long a stream waits for its job's notification before it reads anyway: a
#: backstop for a notification lost where the listener cannot see it.
_IDLE_READ_S = 15.0
#: The clock a stream reads on while nothing listens for job events: before the
#: listener first connects, while it is lost, and where there is no signal.
_POLL_INTERVAL_S = 1.0
#: A comment frame after this long without one keeps proxies from reaping an
#: idle connection. It goes out at the first read after that, and reads come at
#: least every ``_IDLE_READ_S``, so two frames can be up to the sum of the two
#: apart. The web client gives up a stream that delivers nothing for 45 s
#: (``STREAM_IDLE_TIMEOUT_MS`` in ``apps/frontend/src/lib/api/streamWatchdog.ts``).
#: Keep that sum well under it, and raise both together.
_KEEPALIVE_S = 15.0
#: A catch-up page is up to ``_EVENT_PAGE_SIZE`` frames with nothing to wait
#: for between them. After this many frames, or this many characters, the
#: stream lets the loop run other work before it renders the rest.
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
        # jsonb's text never holds a line break (see the module docstring). A
        # frame does not rely on that: encoded again, the text is one line.
        return json.dumps(json.loads(stored, strict=False), separators=(",", ":"))
    return stored


def _sse_frame(event: dict[str, Any]) -> str:
    """Render one stored event as an SSE frame with a safe event name.

    The data is :class:`~cloud_agent.schemas.AgentJobEvent`'s JSON, field by
    field and in its order, with the stored payload text as ``payload``.
    """
    event_type = event["event_type"]
    # fullmatch, not match: `$` also matches before a trailing newline, so
    # `match()` would accept "message\n" — exactly the value this guard
    # exists to reject, since the newline splits the SSE frame.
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

    Messages and jobs come in chronological order. Wide messages are explicit
    previews with a chunked detail endpoint. The waiting queue is its own read
    (``/threads/{id}/messages``).
    """
    job_store = _require_store(store)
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
    message = await _require_store(store).conversation_queries.get_thread_message_chunk(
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

    Every number is derived from the rows each turn writes anyway, with
    nothing recorded for this endpoint alone, so every thread answers it in
    full. Measures the thread's runtime does not report come back ``null``
    rather than zero.
    """
    job_store = _require_store(store)
    # thread_stats is scoped to the caller's own, undeleted job and
    # answers the 404 itself; see get_agent_thread.
    result = await job_store.execution_queries.thread_stats(job_id=job_id, user_id=user["user_id"])
    if result is None:
        raise typed_error(404, "not_found", f"No thread for {job_id}")
    return AgentThreadStatsResponse(thread_id=result["thread_id"], **asdict(result["stats"]))


@router.get("/jobs/{job_id}/thread/events", response_model=AgentThreadEventsResponse)
async def list_agent_thread_events(
    job_id: str,
    after: int = Query(0, ge=0, description="Return events with a global id greater than this."),
    limit: int = Query(_EVENT_PAGE_SIZE, ge=1, le=1000),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _ThreadsStorage | None = Depends(get_storage),
) -> Response:
    """Page every turn's event log, with payloads and turn labels intact."""
    job_store = _require_store(store)
    # list_thread_events_after is scoped to the caller's own, undeleted job
    # and answers the 404 itself; see get_agent_thread.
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
    return _events_page(_THREAD_EVENTS_PAGE, page)


@router.get("/jobs/{job_id}/events", response_model=AgentJobEventsResponse)
async def list_agent_job_events(
    job_id: str,
    after: int = Query(0, ge=0, description="Return events with a global id greater than this."),
    limit: int = Query(_EVENT_PAGE_SIZE, ge=1, le=1000),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _ThreadsStorage | None = Depends(get_storage),
) -> Response:
    """Page through a job's append-only event log (non-streaming)."""
    job_store = _require_store(store)
    await _require_owned_job(job_store.conversation_queries, job_id, user)
    events = await job_store.execution_queries.list_events_after(
        job_id=job_id, after_id=after, limit=limit
    )
    page = AgentJobEventsResponse(
        events=[_event_response(event) for event in events],
        next_cursor=events[-1]["id"] if events else after,
    )
    return _events_page(_JOB_EVENTS_PAGE, page)


_Page = TypeVar("_Page", AgentThreadEventsResponse, AgentJobEventsResponse)
_THREAD_EVENTS_PAGE = TypeAdapter(AgentThreadEventsResponse)
_JOB_EVENTS_PAGE = TypeAdapter(AgentJobEventsResponse)


def _events_page(adapter: TypeAdapter[_Page], page: _Page) -> Response:
    """``page`` encoded as FastAPI encodes a response model, its payloads flattened if need be.

    pydantic encodes a value nested at most 255 levels deep. What is stored
    now nests no deeper than ``MAX_EVENT_PAYLOAD_DEPTH``, but a payload stored
    before could, and every page that held it failed. Such a page is encoded
    again with each payload flattened as it would be stored now.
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
    return Response(content, media_type="application/json")


async def _finished_job_frames(
    job_store: _ThreadsStorage,
    job_id: str,
    user_id: str,
    cursor: int,
    stream_state: JobStreamState,
) -> AsyncIterator[str]:
    """Drain a finished job's remaining events, then announce its end.

    Drain to exhaustion before announcing the end. A single extra page is not
    enough: a client attaching to a finished job with more than two pages of
    backlog would see job_finished, close, and lose the rest. The pages are the
    stream's own read, so their frames are rendered as the stream's are.
    """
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
    after: int = Query(0, ge=0),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _ThreadsStorage | None = Depends(get_storage),
    signal: JobEventSignal | None = Depends(get_job_event_signal),
) -> StreamingResponse:
    """Stream a job's events as SSE, resumable via ``Last-Event-ID``.

    Each SSE frame carries the event's global id, so a client that reconnects
    with ``Last-Event-ID`` (or ``after``) resumes exactly where it left off —
    which is what makes the finite stream cap safe for jobs that outlive one
    connection. A stream ends after at most ``OWNER_STREAM_MAX_S`` (15
    minutes), without ``job_finished`` if the job is still going; the client
    reconnects from its cursor, and that request is admitted again. 429 when
    the account already holds as many streams as this process allows one
    account (:mod:`cloud_agent.api._stream_slots`).
    """
    job_store = _require_store(store)
    await _owned_job(job_store.conversation_queries, job_id, user)
    slot = STREAM_SLOTS.acquire(str(user["user_id"]))

    cursor = after
    if last_event_id:
        with contextlib.suppress(ValueError):
            cursor = int(last_event_id)

    async def event_source() -> AsyncIterator[Any]:
        nonlocal cursor
        clock = asyncio.get_running_loop().time
        last_frame = clock()
        # Admission was checked once, for this connection, so the connection
        # does not outlive the cap.
        closes_at = owner_stream_closes_at(clock(), OWNER_STREAM_MAX_S)
        still_admitted = owner_stream_guard(request, str(user["user_id"]))
        # Between reads the stream waits for its job to notify that it stored
        # an event or changed state, and reads again at once. The notification
        # only says when to read; the cursor says what, so one that is lost
        # costs a delay of at most _IDLE_READ_S and never an event. It is
        # subscribed before the first read: a notification that arrives while
        # a read is under way stays set, and the next wait returns at once.
        subscription = signal.subscribe(job_id) if signal is not None else contextlib.nullcontext()
        try:
            with subscription as woken:
                while True:
                    if await request.is_disconnected() or clock() >= closes_at:
                        return
                    if not await still_admitted():
                        return
                    # The next events and the job's state, in one read.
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
                            # A full page: more may already be stored. Catch
                            # up before waiting to be told about anything new.
                            continue
                    elif clock() - last_frame >= _KEEPALIVE_S:
                        # Comment frame: keeps proxies from reaping an idle
                        # connection without polluting the event sequence.
                        yield ": keepalive\n\n"
                        last_frame = clock()

                    if stream_state.state in TERMINAL_STATES:
                        async for frame in _finished_job_frames(
                            job_store, job_id, user["user_id"], cursor, stream_state
                        ):
                            yield frame
                        return

                    # No wait runs past the cap, so the stream ends on time.
                    await _await_next_read(signal, woken, closes_at - clock())
        except asyncio.CancelledError:
            # Client disconnect: the subscription ends with its block, the
            # event log is durable and the client can resume by cursor.
            raise

    return StreamingResponse(
        slot.hold(event_source()),
        media_type="text/event-stream",
        headers=_SSE_HEADERS,
    )
