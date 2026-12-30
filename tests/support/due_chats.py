"""One pass of the periodic sweep, from the first chat to the last."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.application.turns.sweep import SweepCursor, advance_due_chats

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage


async def advance_due(store: Storage, *, owners: Any, github_app: Any = None) -> int:
    """Advance every chat that is due; return how many."""
    return await advance_due_chats(
        store, owners=owners, github_app=github_app, cursor=SweepCursor(after=None)
    )
