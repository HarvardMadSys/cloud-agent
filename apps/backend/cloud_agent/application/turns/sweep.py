"""The periodic sweep over the chats that no request advanced.

A turn can end without its finish route, a process can stop between that end and what follows it,
and a goal's wakeup can become due later. This finds those chats and calls :func:`advance`.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from cloud_agent.application.turns.advance import advance
from cloud_agent.domain.ids import new_thread_id
from cloud_agent.domain.queued_turns import MAX_QUEUED_TURNS_SETTING
from cloud_agent.settings import integer_setting

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from cloud_agent.source_control.source_control_runtime import GitHubAppSource
    from cloud_agent.storage.assembly import Storage

#: How many chats are advanced at a time, so that a few for which GitHub is slow to answer do not
#: hold up the others. Each can take one of the few database connections that requests use too.
_CHATS_AT_A_TIME = 4
#: How many ids are read at a time. Each read goes over the whole backlog, so small pages would
#: spend the pass on reading. A chat that needs nothing by the time it is reached costs little.
_PAGE_SIZE = 1000


@dataclass
class SweepCursor:
    """After which chat the next pass begins; ``None`` for the first one.

    It is lost with the process. A new one begins at a random place, because passes that are cut
    short, with a restart after each few, would otherwise never reach the chats with the last ids.
    """

    after: str | None = field(default_factory=new_thread_id)


async def advance_due_chats(
    store: Storage, *, owners: Any, github_app: GitHubAppSource | None, cursor: SweepCursor
) -> int:
    """Advance every chat that is due, once; return how many were begun with.

    A pass that is cut short leaves ``cursor`` behind the last chat that it began with. The next
    pass goes on from there, and then to the ones before it.
    """
    places = asyncio.Semaphore(_CHATS_AT_A_TIME)
    begun = 0

    async def look_at(thread_id: str) -> None:
        try:
            await advance(
                store,
                thread_id=thread_id,
                owners=owners,
                github_app=github_app,
                wait_for_goal=True,
            )
        finally:
            places.release()

    async with asyncio.TaskGroup() as chats:
        async for thread_id in _due_chats(store, cursor):
            await places.acquire()
            # Before the chat is looked at: one that outlasts the pass would come first in every
            # pass after it.
            cursor.after = thread_id
            chats.create_task(look_at(thread_id))
            begun += 1
    cursor.after = None
    return begun


async def _due_chats(store: Storage, cursor: SweepCursor) -> AsyncIterator[str]:
    """The due chats from ``cursor`` to the last id, then those from the first id to ``cursor``."""
    began = after = cursor.after
    around = False
    while True:
        page = await store.conversation_queries.chats_to_advance(
            limit=_PAGE_SIZE,
            after=after,
            max_queued_turns_per_user=integer_setting(MAX_QUEUED_TURNS_SETTING),
        )
        for after in page:
            if around and began is not None and after > began:
                return
            yield after
        if len(page) < _PAGE_SIZE:
            if around or began is None:
                return
            around, after = True, None


__all__ = ["SweepCursor", "advance_due_chats"]
