"""The home page's work insights: suggestions and the avatar's habitat."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, Response

from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import get_storage, require_store
from cloud_agent.insights.insights_cache import current_insights
from cloud_agent.insights.work_insights import ACTIVITY_LIMIT, WorkInsights

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

router = APIRouter(prefix="/v1/agent/insights", tags=["insights"])


@router.get("", response_model=WorkInsights)
async def read_insights(
    response: Response,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> WorkInsights:
    """Derive the owner's suggestions and avatar from their latest requests."""
    response.headers["Cache-Control"] = "no-store"
    user_id = user["user_id"]
    storage = require_store(store)
    messages = await storage.work_insights.recent_requests(user_id, ACTIVITY_LIMIT)
    chosen = await storage.user_profile.companions([user_id])
    # Reading fifty long requests takes long enough to hold up the event loop.
    return await asyncio.to_thread(current_insights, user_id, messages, chosen.get(user_id))
