"""Cross-task usage aggregation for administrators, from what each turn's agent reported."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any, Protocol

from fastapi import Depends, HTTPException, Query, Request
from pydantic import AwareDatetime  # noqa: TC002 — FastAPI resolves this at runtime.

from cloud_agent.api._admin_router import admin_router
from cloud_agent.api.deps import get_storage, require_store
from cloud_agent.api.owner_usage import usage_error
from cloud_agent.logging_utils import get_logger
from cloud_agent.ports.admin_queries import (
    AdminUsageQueries,
    UsageQueryTooLarge,
    UsageQueryUnavailable,
)
from cloud_agent.usage.admin_usage import (
    MAX_USAGE_RESPONSE_BYTES,
    AdminUsageAccount,
    AdminUsageBreakdown,
    AdminUsageDayCost,
    AdminUsagePreviousCost,
    AdminUsageProvidedCost,
    AdminUsageResponse,
    day_buckets,
    days_before,
    days_breakdown,
    ranked_breakdown,
    resolve_usage_window,
    window_days,
)
from cloud_agent.usage.usage_batches import window_usage

if TYPE_CHECKING:
    from datetime import date

logger = get_logger(__name__)


class _AdminUsageStorage(Protocol):
    """The one projection this module's handlers reach the storage layer for."""

    admin_usage: AdminUsageQueries


_TOO_LARGE = "usage_query_too_large"
_UNAVAILABLE = "usage_temporarily_unavailable"
_SUPPORTED_QUERY_KEYS = frozenset({"since", "until", "user_id", "model", "runtime", "repo"})


router = admin_router("/admin/agent/usage")


def get_admin_usage_queries(
    store: _AdminUsageStorage | None = Depends(get_storage),
) -> AdminUsageQueries:
    """Expose only the bounded aggregate projections to this route."""
    return require_store(store).admin_usage


@router.get("", response_model=AdminUsageResponse)
async def get_admin_usage(
    request: Request,
    since: AwareDatetime | None = None,
    until: AwareDatetime | None = None,
    user_id: str | None = Query(None, max_length=256),
    model: str | None = Query(None, max_length=256),
    runtime: str | None = Query(None, max_length=128),
    repo: str | None = Query(None, max_length=256),
    queries: AdminUsageQueries = Depends(get_admin_usage_queries),
) -> AdminUsageResponse:
    """Aggregate cached usage for runs created in ``[since, until)``."""
    # Dropping an unsupported filter would answer for a wider cohort than the one asked for.
    unknown = sorted(set(request.query_params) - _SUPPORTED_QUERY_KEYS)
    if unknown:
        raise HTTPException(status_code=422, detail=f"Unsupported filter: {unknown[0]!r}.")
    for value in (user_id, model, runtime, repo):
        if value == "":
            raise HTTPException(status_code=422, detail="An empty filter is not a filter.")
    try:
        window = resolve_usage_window(since=since, until=until)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    since, until = window

    try:
        usage = await window_usage(
            queries,
            since=since,
            until=until,
            user_id=user_id,
            model=model,
            runtime=runtime,
            repo=repo,
        )
    except UsageQueryTooLarge:
        raise usage_error(
            422, _TOO_LARGE, "Narrow the time range or add a user or model filter."
        ) from None
    except UsageQueryUnavailable:
        logger.warning("agent_admin_usage_read_failed")
        raise usage_error(
            503, _UNAVAILABLE, "Usage could not be read right now. Please try again."
        ) from None

    response = AdminUsageResponse(
        summary=usage.summary,
        days=days_breakdown(usage.by_day, buckets=day_buckets(since=since, until=until)),
        by_user=ranked_breakdown(usage.by_user),
        by_model=ranked_breakdown(usage.by_model),
    )
    try:
        await _add_accounts(response, queries)
        # The relay records requests by account and model only: narrowed by agent
        # or repository, its record would answer for a wider selection.
        if runtime is None and repo is None:
            await _add_provided_cost(
                response,
                queries,
                days=window_days(since=since, until=until),
                user_id=user_id,
                model=model,
            )
    except UsageQueryUnavailable:
        logger.warning("agent_admin_usage_read_failed")
        raise usage_error(
            503, _UNAVAILABLE, "Usage could not be read right now. Please try again."
        ) from None
    # Refused whole: trimming days or groups would answer a different question.
    if len(response.model_dump_json().encode()) > MAX_USAGE_RESPONSE_BYTES:
        raise usage_error(422, _TOO_LARGE, "Narrow the time range or add a user or model filter.")
    return response


def _ranked_keys(ranked: AdminUsageBreakdown) -> list[str]:
    return [group.key for group in ranked.groups if group.key is not None]


async def _add_accounts(response: AdminUsageResponse, queries: AdminUsageQueries) -> None:
    states = await queries.account_states(_ranked_keys(response.by_user))
    response.accounts = {
        account: AdminUsageAccount.model_validate({"status": status, "admission": admission})
        for account, (status, admission) in states.items()
    }


async def _add_provided_cost(
    response: AdminUsageResponse,
    queries: AdminUsageQueries,
    *,
    days: tuple[date, date],
    user_id: str | None,
    model: str | None,
) -> None:
    rows = await queries.provided_cost(
        first_day=days[0],
        last_day=days[1],
        user_id=user_id,
        model=model,
        user_ids=_ranked_keys(response.by_user),
        models=_ranked_keys(response.by_model),
        by_day=True,
    )
    # Whole UTC days before this window's: the previous window would share the day this one
    # starts in.
    before = days_before(first_day=days[0], last_day=days[1])
    before_rows = await queries.provided_cost(
        first_day=before[0],
        last_day=before[1],
        user_id=user_id,
        model=model,
        user_ids=[],
        models=[],
        by_day=False,
    )
    response.provided_cost = _provided_cost(rows, days, before_rows, before)


def _total(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The relay rows' sum, zero where it recorded nothing."""
    total = next((row for row in rows if row["level"] == "total"), None)
    return total or dict.fromkeys(
        ("cost_microusd", "requests", "estimated_requests", "unpriced_requests"), 0
    )


def _cost_by_day(rows: list[dict[str, Any]], days: tuple[date, date]) -> list[AdminUsageDayCost]:
    """Every day of ``days``, one without a recorded request included."""
    recorded = {row["day"]: row for row in rows if row["level"] == "day"}
    nothing = {"cost_microusd": 0, "requests": 0, "unpriced_requests": 0}
    count = (days[1] - days[0]).days + 1
    return [
        AdminUsageDayCost(
            date=day.isoformat(),
            cost_microusd=int(recorded.get(day, nothing)["cost_microusd"]),
            requests=int(recorded.get(day, nothing)["requests"]),
            unpriced_requests=int(recorded.get(day, nothing)["unpriced_requests"]),
        )
        for day in (days[0] + timedelta(days=at) for at in range(count))
    ]


def _cost_by(level: str, column: str, rows: list[dict[str, Any]]) -> dict[str, int]:
    """The cost of each account or model, without one that no price is known for."""
    return {
        str(row[column]): int(row["cost_microusd"])
        for row in rows
        if row["level"] == level and row["unpriced_requests"] < row["requests"]
    }


def _provided_cost(
    rows: list[dict[str, Any]],
    days: tuple[date, date],
    before_rows: list[dict[str, Any]],
    before: tuple[date, date],
) -> AdminUsageProvidedCost:
    """Shape the relay's rows: their sum, its part of each ranked key and day, the days before."""
    total = _total(rows)
    previous = _total(before_rows)
    return AdminUsageProvidedCost(
        first_day=days[0],
        last_day=days[1],
        cost_microusd=int(total["cost_microusd"]),
        requests=int(total["requests"]),
        estimated_requests=int(total["estimated_requests"]),
        unpriced_requests=int(total["unpriced_requests"]),
        by_user=_cost_by("user", "user_id", rows),
        by_model=_cost_by("model", "model", rows),
        by_day=_cost_by_day(rows, days),
        previous=AdminUsagePreviousCost(
            first_day=before[0],
            last_day=before[1],
            cost_microusd=int(previous["cost_microusd"]),
            requests=int(previous["requests"]),
            unpriced_requests=int(previous["unpriced_requests"]),
        ),
    )
