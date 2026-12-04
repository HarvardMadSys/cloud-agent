"""An owner's change stream: one SSE connection per browser, for their whole account.

The chat list, the sidebar and an open conversation used to ask for state,
title and pull request link every few seconds. A tab now holds this stream, one
tab per browser and account, and relays it to the account's other tabs (each tab
holds its own where the browser cannot coordinate tabs). The stream
sends each changed job or thread the moment Postgres says it changed
(migration ``0031``): its id, its ``revision`` and the values the tab shows.
A thread also carries its goal's ``goal_revision``, so a tab can tell a goal
written elsewhere from a stored answer (see :func:`_thread`).
A job's usage is sent when it changes (migration ``0032``), as its usage read
returns it. The message queue and tool approvals are named as hints, and the
tab reads that one thing again: both are lists. A pull request a turn opened
arrives on the job itself (``published_pr_url``). Lists still
read their own pages; what they no longer do is ask on a clock. The owner's
tabs are woken by the same notification, and tabs told of the same changes
share one read of them
(:class:`~cloud_agent.workers.owner_change_signal.SharedReads`).

The stream replays nothing. It says ``hello`` once it collects the owner's
changes, so a tab that reads its lists after that misses none, and
``resync`` when changes may have been missed while the process was not
listening. ``live`` in both says whether pushes are flowing at all; while it is
false a tab keeps reading on its own clock.

It ends within ``OWNER_STREAM_MAX_S``, as every owner stream does: admission is
checked when it opens, and the tab's reconnect, whose ``hello`` has it read its
lists again, is admitted afresh.
"""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any, Protocol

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

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from cloud_agent.ports import ConversationQueries, LedgerRepository


router = APIRouter(prefix="/v1/agent")

#: A comment frame after this long without a frame keeps proxies from reaping
#: an idle connection. It is also how the web client tells a live connection
#: from a dead one: it gives up a stream that delivers nothing for 45 s
#: (``STREAM_IDLE_TIMEOUT_MS`` in ``apps/frontend/src/lib/api/streamWatchdog.ts``).
#: Keep this well under that, and raise both together.
_KEEPALIVE_S = 15.0

_SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}


class _ChangesStorage(Protocol):
    """The capabilities the change stream reads through: rows, and usage."""

    conversation_queries: ConversationQueries
    ledger: LedgerRepository


def _frame(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


def _job(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "thread_id": row["thread_id"],
        "revision": row["revision"],
        "state": row["state"],
        "conversation_state": row.get("conversation_state"),
        "published_pr_url": row.get("published_pr_url"),
    }


def _thread(row: dict[str, Any]) -> dict[str, Any]:
    """A conversation's push.

    A tab skips its reads for a push one revision after the last it was sent
    in which only ``revision`` and ``updated_at`` moved: that is a stored
    answer (``onlyActivityMoved`` in the web app's ``agentPush.ts``). So a
    write that moves ``updated_at`` and changes something a tab reads must
    change a value here too, or come with a job's push or a hint. Every goal
    write moves ``updated_at``, and ``goal_revision`` is what it changes here.
    A write that leaves ``updated_at`` alone still moves ``revision``, so a
    push that merged it with an answer is more than one revision on, and is
    read for.

    The tab compares two pushes field by field with ``===``, so each value
    here is flat: a string, a number, a boolean or ``None``.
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
    store: _ChangesStorage, signal: OwnerChangeSignal, user_id: str, changes: OwnerChanges
) -> dict[str, list[dict[str, Any]]]:
    """The current values of the changed jobs and threads, as the owner holds them.

    Every tab the owner has open is woken by the same notifications and takes
    the same changes, so the tabs share one read: one of exactly these rows,
    made since the newest notification among them. A tab whose changes differ
    (it opened later, or was still sending when one arrived) reads its own.
    The tabs that share a read get the same row objects, so a tab only reads
    them: each frame is built anew (``_job``, ``_thread``), and no row is
    changed.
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
    store: _ChangesStorage,
    signal: OwnerChangeSignal,
    user_id: str,
    job_id: str,
    *,
    after: int,
) -> dict[str, Any]:
    """A job's usage as its usage read returns it; only its id if it is not theirs.

    Each of the owner's tabs is woken by the same notification, so they share
    one read: one made since the notification that woke this stream.
    """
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
    store: _ChangesStorage | None = Depends(get_storage),
    signal: OwnerChangeSignal | None = Depends(get_owner_change_signal),
) -> StreamingResponse:
    """Stream the caller's changed jobs and conversations as SSE.

    Events: ``hello`` and ``resync`` carry ``{"live": bool}``; ``job`` and
    ``thread`` carry the row's current values and its ``revision``, or
    ``{"id": ..., "deleted": true}`` once it is gone; ``usage`` carries the
    job's ``{"id": ..., "usage": ...}`` as ``GET /v1/agent/jobs/{id}/usage``
    returns it; ``mcp`` (a job) and ``queue`` and ``question`` (a conversation) carry only
    ``{"id": ...}``: read that again. 404 where this
    process pushes nothing, which a tab treats as "keep reading on a clock".
    The stream ends after at most ``OWNER_STREAM_MAX_S`` (15 minutes); the tab
    reconnects, is admitted again, and its ``hello`` has it read its lists.
    429 when the account already holds as many streams as this process allows
    one account (:mod:`cloud_agent.api._stream_slots`).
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
        # Admission was checked once, for this connection, so the connection
        # does not outlive the cap.
        closes_at = owner_stream_closes_at(clock(), OWNER_STREAM_MAX_S)
        still_admitted = owner_stream_guard(request, user_id)
        with signal.subscribe(user_id) as subscription:
            yield _frame("hello", {"live": signal.listening})
            while True:
                remaining = closes_at - clock()
                if remaining <= 0 or await request.is_disconnected():
                    return
                if not await still_admitted():
                    return
                woken = await subscription.wait(min(_KEEPALIVE_S, remaining))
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
