"""The first round of a goal that its owner has just set or resumed."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from cloud_agent.application.detached_work import start_detached
from cloud_agent.application.turns.advance import advance

if TYPE_CHECKING:
    from cloud_agent.source_control.source_control_runtime import GitHubAppSource
    from cloud_agent.storage.assembly import Storage

#: How long setting or resuming a goal waits for its first round. The check of the owner's access
#: to the repository may ask GitHub.
START_WAIT_S = 5.0

#: The start under way of each chat, so that requests in quick succession do not start one each.
_starts: dict[str, asyncio.Task[None]] = {}
#: The chats whose goal was written since their start last looked for a wakeup.
_written: set[str] = set()


async def start_goal(
    store: Storage,
    *,
    thread_id: str,
    owners: Any,
    github_app: GitHubAppSource | None,
) -> None:
    """Advance the chat, whose goal's wakeup the caller has just stored.

    Waits up to :data:`START_WAIT_S`, so that the caller's answer finds the round, and goes on
    without the caller after that. The wakeup is durable and leased: a pass at the same moment
    takes it or finds it taken, and one that fails here is left to the pass. A chat has one start
    at a time, which looks again for a write that came meanwhile.
    """

    async def start() -> None:
        try:
            while thread_id in _written:
                _written.discard(thread_id)
                await advance(
                    store,
                    thread_id=thread_id,
                    owners=owners,
                    github_app=github_app,
                    wait_for_goal=True,
                )
        finally:
            _written.discard(thread_id)
            del _starts[thread_id]

    _written.add(thread_id)
    if thread_id not in _starts:
        _starts[thread_id] = start_detached(start())
    await asyncio.wait({_starts[thread_id]}, timeout=START_WAIT_S)


__all__ = ["start_goal"]
