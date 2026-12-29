"""The Usage page: an owner's containers, their past use, and model usage.

Model usage is the admin Usage aggregation selected for this owner's runs.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import get_storage, require_store
from cloud_agent.api.errors import error_detail
from cloud_agent.domain.cursors import decode_cursor
from cloud_agent.logging_utils import get_logger
from cloud_agent.ports.admin_queries import (
    AdminUsageQueries,
    UsageQueryUnavailable,
    UsageSelection,
)
from cloud_agent.usage.admin_usage import (
    MAX_USAGE_RESPONSE_BYTES,
    bucket_days,
    ranked_breakdown,
)
from cloud_agent.usage.owner_usage import (
    CONTAINER_CURSOR_SCOPE,
    DEFAULT_CONTAINER_PAGE,
    MAX_CONTAINER_PAGE,
    OwnerContainerCursor,
    OwnerContainerList,
    OwnerResourceHistory,
    OwnerTokenUsage,
)
from cloud_agent.usage.usage_range import (
    RangePreset,
    UsageRange,
    bucket_key,
    buckets,
    resolve_range,
)

if TYPE_CHECKING:
    from cloud_agent.ports import OwnerUsageQueries

logger = get_logger(__name__)


class _OwnerUsageStorage(Protocol):
    owner_usage: OwnerUsageQueries
    admin_usage: AdminUsageQueries


class _UsageRangeStorage(Protocol):
    """What resolving a range reads: the owner's first record, for ``all``."""

    owner_usage: OwnerUsageQueries


def _no_store(response: Response) -> None:
    """Current use and an owner's history must not outlive the read."""
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/v1/agent/usage",
    tags=["usage"],
    dependencies=[Depends(_no_store)],
)

RANGE_QUERY = Query(
    None,
    alias="range",
    description=(
        "today, 7d, 30d or all, in UTC days; 7d when absent. `all` starts at the "
        "owner's earliest retained run or container and is never narrowed."
    ),
)
DEFAULT_RANGE: RangePreset = "7d"

_RESPONSE_TOO_LARGE = "usage_response_too_large"
_UNAVAILABLE = "usage_temporarily_unavailable"


def usage_error(status: int, error_type: str, message: str) -> HTTPException:
    """The client's error envelope: its ``type`` is what a page translates."""
    return HTTPException(
        status_code=status,
        detail=error_detail(error_type, message, code=status),
    )


def usage_unavailable() -> HTTPException:
    """Usage could not be read in time; never a partial sum."""
    logger.warning("agent_owner_usage_read_failed")
    return usage_error(503, _UNAVAILABLE, "Usage could not be read right now. Please try again.")


async def resolve_period(
    store: _UsageRangeStorage, user_id: str, preset: RangePreset | None
) -> UsageRange:
    """Resolve the one range every half of the page reads; ``7d`` when none is named."""
    preset = preset or DEFAULT_RANGE
    first = await store.owner_usage.first_record_at(user_id) if preset == "all" else None
    return resolve_range(preset, first_record_at=first)


@router.get("/containers", response_model=OwnerContainerList)
async def list_owner_containers(
    cursor: str | None = Query(None, max_length=2048),
    limit: int = Query(DEFAULT_CONTAINER_PAGE, ge=1, le=MAX_CONTAINER_PAGE),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _OwnerUsageStorage | None = Depends(get_storage),
) -> OwnerContainerList:
    """The owner's containers, active first, with counts and current use over all."""
    try:
        after = decode_cursor(cursor, OwnerContainerCursor, CONTAINER_CURSOR_SCOPE)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return await require_store(store).owner_usage.containers(
        user["user_id"], cursor=after, limit=limit
    )


@router.get("/resources", response_model=OwnerResourceHistory)
async def read_owner_resources(
    period: RangePreset | None = RANGE_QUERY,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _OwnerUsageStorage | None = Depends(get_storage),
) -> OwnerResourceHistory:
    """Running time and measured CPU and memory per UTC bucket of the range."""
    usage_store = require_store(store)
    resolved = await resolve_period(usage_store, user["user_id"], period)
    history = await usage_store.owner_usage.resource_history(
        user["user_id"], buckets=buckets(resolved.since, resolved.until, resolved.bucket)
    )
    history.period = resolved
    # Named as the token history names them, also a first week or month that the range begins
    # inside: the Usage page joins the two histories by date.
    for day in history.days:
        day.date = bucket_key(day.since, resolved.bucket)
    return history


@router.get("/tokens", response_model=OwnerTokenUsage)
async def read_owner_tokens(
    period: RangePreset | None = RANGE_QUERY,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _OwnerUsageStorage | None = Depends(get_storage),
) -> OwnerTokenUsage:
    """Agent-reported model usage of the owner's runs created in the range; never a partial sum."""
    usage_store = require_store(store)
    resolved = await resolve_period(usage_store, user["user_id"], period)
    generated_at = datetime.now(UTC)
    try:
        usage = await usage_store.admin_usage.sums(
            UsageSelection(user_id=user["user_id"], since=resolved.since, until=resolved.until),
            by=("bucket", "model"),
            bucket=resolved.bucket,
        )
    except UsageQueryUnavailable:
        raise usage_unavailable() from None
    result = OwnerTokenUsage(
        since=resolved.since,
        until=resolved.until,
        generated_at=generated_at,
        summary=usage.total,
        days=bucket_days(
            usage.by["bucket"],
            buckets(resolved.since, resolved.until, resolved.bucket),
            resolved.bucket,
        ),
        by_model=ranked_breakdown(usage.by["model"]),
        period=resolved,
    )
    if len(result.model_dump_json().encode()) > MAX_USAGE_RESPONSE_BYTES:
        raise usage_error(422, _RESPONSE_TOO_LARGE, "This period's usage is too large to send.")
    return result
