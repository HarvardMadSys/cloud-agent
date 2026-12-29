"""The live half of a turn's trajectory: what its log gains, as server-sent events."""

from __future__ import annotations

import asyncio
import contextlib
import json
from dataclasses import asdict
from typing import TYPE_CHECKING, Annotated, Any, Final, Protocol

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import StreamingResponse

from cloud_agent.api import _live_stream
from cloud_agent.api._owner_auth import (
    OWNER_STREAM_MAX_S,
    _require_owned_job,
    owner_stream_closes_at,
    owner_stream_guard,
    require_agent_owner,
)
from cloud_agent.api._stream_slots import STREAM_SLOTS
from cloud_agent.api._trajectory_views import record_json, timing_fields
from cloud_agent.api.deps import get_job_event_signal, get_storage, require_store
from cloud_agent.domain.execution import TERMINAL_STATES
from cloud_agent.domain.trajectory import LogPlace
from cloud_agent.schemas.trajectory import MAX_TIMED_ATTEMPTS, AgentTrajectoryAttemptTiming
from cloud_agent.workers.job_event_signal import (  # noqa: TC001 — FastAPI resolves it.
    JobEventSignal,
)
from cloud_agent.workers.stop_notice import STOP_NOTICE, ProcessStopping
from cloud_agent_shared.storable_fields import BIGINT_MAX, INTEGER_MAX

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from cloud_agent.domain.trajectory import StoredRecord, TurnState
    from cloud_agent.ports import ConversationQueries, Trajectories


class _StreamStorage(Protocol):
    """The capabilities the stream reaches for."""

    conversation_queries: ConversationQueries
    trajectories: Trajectories


router = APIRouter(prefix="/v1/agent", tags=["trajectory"])

#: How many records a stream reads at a time.
_RECORDS_PER_PAGE: Final = 500
#: A record's place, as an event is named and as a stream is asked to go on after one.
_PLACE_PATTERN: Final = r"^[0-9]{1,19}\.[0-9]{1,10}$"


def _place(text: str) -> LogPlace | None:
    """The place that ``text`` names, or None for one that this server cannot have sent."""
    attempt_id, _, seq = text.partition(".")
    if not (attempt_id.isascii() and seq.isascii() and attempt_id.isdigit() and seq.isdigit()):
        return None
    place = LogPlace(int(attempt_id), int(seq))
    return place if place.attempt_id <= BIGINT_MAX and place.seq <= INTEGER_MAX else None


def _record_frame(record: StoredRecord) -> str:
    place = LogPlace(record.attempt_id, record.seq)
    return f"id: {place}\nevent: record\ndata: {record_json(record)}\n\n"


def _turn_frame(turn: TurnState) -> str:
    return f"event: turn\ndata: {json.dumps(asdict(turn), separators=(',', ':'))}\n\n"


class _Reader:
    """One stream's reading of a turn, and how far its client has been told."""

    def __init__(self, store: _StreamStorage, job_id: str, user_id: str, after: LogPlace) -> None:
        self._trajectories = store.trajectories
        self._job_id = job_id
        self._user_id = user_id
        self._after = after
        self._attempts: str | None = None
        self._turn: TurnState | None = None
        #: Whether the client has all there is, for now.
        self.caught_up = False
        #: Whether the turn has ended and the client knows, or the turn is no longer the user's.
        self.over = False

    async def frames(self) -> AsyncIterator[str]:
        """What there is to tell: attempts that changed, records, and then how the turn stands."""
        news = await self._trajectories.news(
            job_id=self._job_id,
            user_id=self._user_id,
            after=self._after,
            limit=_RECORDS_PER_PAGE,
        )
        if news is None:
            self.over = True
            return
        if news.attempts != self._attempts:
            async for frame in self._attempt_frames():
                yield frame
            self._attempts = news.attempts
        pace, unsent = _live_stream.Pace(), len(news.records)
        for record in _live_stream.taken(news.records):
            place, frame = LogPlace(record.attempt_id, record.seq), _record_frame(record)
            del record  # not held while the client takes its frame
            self._after, unsent = place, unsent - 1
            yield frame
            await pace.sent(frame)
        self.caught_up = not unsent and not news.more
        if not unsent:
            self._after = news.through
        if self.caught_up and news.turn != self._turn:
            yield _turn_frame(news.turn)
            self._turn = news.turn
        self.over = self.caught_up and news.turn.state in TERMINAL_STATES

    async def _attempt_frames(self) -> AsyncIterator[str]:
        turns = await self._trajectories.attempts(
            [self._job_id], user_id=self._user_id, limit=MAX_TIMED_ATTEMPTS
        )
        for attempt in turns.get(self._job_id, ()):
            view = AgentTrajectoryAttemptTiming(**timing_fields(attempt))
            yield f"event: attempt\ndata: {view.model_dump_json()}\n\n"


@router.get("/jobs/{job_id}/trajectory/stream")
async def stream_turn_trajectory(
    job_id: str,
    request: Request,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
    after: Annotated[
        str, Query(pattern=_PLACE_PATTERN, description="The place of the last record held.")
    ] = "0.0",
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _StreamStorage | None = Depends(get_storage),
    signal: JobEventSignal | None = Depends(get_job_event_signal),
) -> StreamingResponse:
    """Stream what a turn's log gains as SSE, resumable via ``Last-Event-ID`` or ``after``.

    ``record`` is one record of the log and has its place as the event's id. ``attempt`` says how
    an attempt stands (``AgentTrajectoryAttemptTiming``), before the first record of a new one and
    whenever it changes. ``turn`` says how the turn stands once every record so far was sent, and
    the stream closes after the one that says the turn has ended.

    A stream ends after at most ``OWNER_STREAM_MAX_S`` all the same; the client goes on from its
    last record. 429 when the account holds too many streams.
    """
    trajectory_store = require_store(store)
    await _require_owned_job(trajectory_store.conversation_queries, job_id, user)
    slot = STREAM_SLOTS.acquire(str(user["user_id"]))
    place = (_place(last_event_id) if last_event_id else None) or _place(after) or LogPlace()

    async def event_source() -> AsyncIterator[str]:
        clock = asyncio.get_running_loop().time
        last_frame = clock()
        closes_at = owner_stream_closes_at(clock(), OWNER_STREAM_MAX_S)
        still_admitted = owner_stream_guard(request, str(user["user_id"]))
        reader = _Reader(trajectory_store, job_id, user["user_id"], place)
        # The notification only says when to read and the place says what, so a lost one costs a
        # delay, never a record. Subscribed before the first read: one that arrives while a read
        # is under way stays set.
        subscription = signal.subscribe(job_id) if signal is not None else contextlib.nullcontext()
        with subscription as woken:
            while True:
                if STOP_NOTICE.given or await request.is_disconnected() or clock() >= closes_at:
                    return
                if not await still_admitted():
                    return
                async for frame in reader.frames():
                    yield frame
                    last_frame = clock()
                if reader.over:
                    return
                if not reader.caught_up:
                    continue
                if clock() - last_frame >= _live_stream.KEEPALIVE_S:
                    yield ": keepalive\n\n"
                    last_frame = clock()
                try:
                    async with STOP_NOTICE.ends_wait():
                        await _live_stream.next_read(signal, woken, closes_at - clock())
                except ProcessStopping:
                    return

    return StreamingResponse(
        slot.hold(event_source()),
        media_type="text/event-stream",
        headers=_live_stream.SSE_HEADERS,
    )
