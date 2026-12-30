"""An owner's change stream: one SSE connection per browser, for their whole account.

Each changed job or thread is sent the moment Postgres says it changed. The stream replays
nothing: ``hello`` comes once it collects the owner's changes, so a tab that reads its lists
after that misses none, and ``resync`` when changes may have been missed. ``live`` in both says
whether pushes are flowing; while it is false a tab reads on its own clock. ``quiet_ms`` in
``hello`` says for how long before it nothing of the owner's changed, so a page opened within
that time need not read again what it read before the stream was up.
"""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from cloud_agent.api._job_views import _iso
from cloud_agent.api._owner_auth import (
    OWNER_STREAM_MAX_S,
    owner_stream_closes_at,
    owner_stream_guard,
    require_agent_owner,
)
from cloud_agent.api._stream_slots import STREAM_SLOTS
from cloud_agent.api.deps import get_owner_change_signal, get_storage, require_store
from cloud_agent.api.errors import typed_error
from cloud_agent.api.usage import job_usage_response
from cloud_agent.workers.owner_change_signal import (
    HINT_KINDS,
    OwnerChanges,
    OwnerChangeSignal,
)
from cloud_agent.workers.stop_notice import STOP_NOTICE, ProcessStopping

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from cloud_agent.storage.assembly import Storage


router = APIRouter(prefix="/v1/agent")

#: A comment frame after this long without one. The web client gives up a stream that delivers
#: nothing for 45 s (``STREAM_IDLE_TIMEOUT_MS``), so keep this well under that.
_KEEPALIVE_S = 15.0

_SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}


def _frame(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


def _job(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "thread_id": row["thread_id"],
        "revision": row["revision"],
        "state": row["state"],
        "conversation_state": row.get("conversation_state"),
        "waiting_for_sign_in": bool(row.get("waiting_for_sign_in")),
        "published_pr_url": row.get("published_pr_url"),
    }


def _thread(row: dict[str, Any]) -> dict[str, Any]:
    """A conversation's push.

    A tab skips its reads for a push one revision after the last in which only ``revision`` and
    ``updated_at`` moved (``onlyActivityMoved`` in ``agentPush.ts``), so a write that changes
    something a tab reads must change a value here too. The tab compares with ``===``, so each
    value is flat.
    """
    return {
        "id": row["id"],
        "revision": row["revision"],
        "title": row["title"],
        "title_source": row["title_source"],
        "pinned_at": _iso(row.get("pinned_at")),
        "archived_at": _iso(row.get("archived_at")),
        "deleted_at": _iso(row.get("deleted_at")),
        "updated_at": _iso(row.get("updated_at")),
        "goal_revision": row["goal_revision"],
    }


async def _rows(
    store: Storage, signal: OwnerChangeSignal, user_id: str, changes: OwnerChanges
) -> dict[str, list[dict[str, Any]]]:
    """The current values of the changed jobs and threads, as the owner holds them.

    Tabs woken by the same notifications share one read and the same row objects, so no row may
    be changed.
    """
    job_ids, thread_ids = sorted(changes.jobs), sorted(changes.threads)
    return await signal.reads.read(
        ("rows", user_id, tuple(job_ids), tuple(thread_ids)),
        after=changes.sequence,
        read=lambda: store.conversation_queries.owner_changes(
            user_id=user_id, job_ids=job_ids, thread_ids=thread_ids
        ),
    )


async def _usage(
    store: Storage,
    signal: OwnerChangeSignal,
    user_id: str,
    job_id: str,
    *,
    after: int,
) -> dict[str, Any]:
    """A job's usage as its usage read returns it; only its id if it is not theirs."""
    usage = await signal.reads.read(
        ("usage", user_id, job_id),
        after=after,
        read=lambda: job_usage_response(store, job_id=job_id, user_id=user_id),
    )
    if usage is None:
        return {"id": job_id}
    return {"id": job_id, "usage": usage.model_dump(mode="json")}


@router.get("/changes")
async def stream_owner_changes(
    request: Request,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
    signal: OwnerChangeSignal | None = Depends(get_owner_change_signal),
) -> StreamingResponse:
    """Stream the caller's changed jobs and conversations as SSE.

    404 where this process pushes nothing. The stream ends after at most ``OWNER_STREAM_MAX_S``.
    """
    job_store = require_store(store)
    if signal is None:
        raise typed_error(
            404, "not_found", "This listener does not push changes; read on a clock instead."
        )
    user_id = str(user["user_id"])
    slot = STREAM_SLOTS.acquire(user_id)

    async def frames() -> AsyncIterator[str]:
        clock = asyncio.get_running_loop().time
        closes_at = owner_stream_closes_at(clock(), OWNER_STREAM_MAX_S)
        still_admitted = owner_stream_guard(request, user_id)
        with signal.subscribe(user_id) as subscription:
            # Subscribed first, so no change falls between the quiet time and the pushes.
            quiet_ms = int(signal.quiet_s(user_id) * 1000)
            yield _frame("hello", {"live": signal.listening, "quiet_ms": quiet_ms})
            while True:
                remaining = closes_at - clock()
                if remaining <= 0 or await request.is_disconnected() or not await still_admitted():
                    return
                try:
                    async with STOP_NOTICE.ends_wait():
                        woken = await subscription.wait(min(_KEEPALIVE_S, remaining))
                except ProcessStopping:
                    return
                changes = subscription.take()
                if changes.resync:
                    yield _frame("resync", {"live": signal.listening})
                if changes.jobs or changes.threads:
                    rows = await _rows(job_store, signal, user_id, changes)
                    found_threads = {row["id"]: row for row in rows["threads"]}
                    for thread_id in sorted(changes.threads):
                        row = found_threads.get(thread_id)
                        yield _frame(
                            "thread",
                            _thread(row) if row else {"id": thread_id, "deleted": True},
                        )
                    found_jobs = {row["id"]: row for row in rows["jobs"]}
                    for job_id in sorted(changes.jobs):
                        row = found_jobs.get(job_id)
                        yield _frame("job", _job(row) if row else {"id": job_id, "deleted": True})
                for kind in HINT_KINDS:
                    for row_id in sorted(changes.hints.get(kind, ())):
                        if kind == "usage":
                            yield _frame(
                                kind,
                                await _usage(
                                    job_store, signal, user_id, row_id, after=changes.sequence
                                ),
                            )
                        else:
                            yield _frame(kind, {"id": row_id})
                if not (woken or changes.resync) and clock() < closes_at:
                    yield ": keepalive\n\n"

    return StreamingResponse(
        slot.hold(frames()), media_type="text/event-stream", headers=_SSE_HEADERS
    )
