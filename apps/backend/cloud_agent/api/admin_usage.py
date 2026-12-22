"""Cross-task usage aggregation for administrators, from what each turn's agent reported."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, Protocol

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import AwareDatetime  # noqa: TC002 — FastAPI resolves this at runtime.

from cloud_agent.api.deps import get_storage, require_store, verify_admin_access
from cloud_agent.api.owner_usage import usage_error
from cloud_agent.domain.execution import TERMINAL_STATES
from cloud_agent.logging_utils import get_logger
from cloud_agent.ports.admin_queries import (
    AdminUsageQueries,
    UsageQueryTooLarge,
    UsageQueryUnavailable,
)
from cloud_agent.usage.admin_usage import (
    MAX_USAGE_ATTEMPTS,
    MAX_USAGE_RESPONSE_BYTES,
    MAX_USAGE_RUNS,
    AdminUsageAccount,
    AdminUsageBreakdown,
    AdminUsagePreviousCost,
    AdminUsageProvidedCost,
    AdminUsageResponse,
    aggregate_prepared,
    breakdown,
    day_buckets,
    days_before,
    days_breakdown,
    prepare_jobs,
    resolve_usage_window,
    window_days,
)

if TYPE_CHECKING:
    from datetime import date, datetime

logger = get_logger(__name__)


class _AdminUsageStorage(Protocol):
    """The one projection this module's handlers reach the storage layer for."""

    admin_usage: AdminUsageQueries


_TOO_LARGE = "usage_query_too_large"
_UNAVAILABLE = "usage_temporarily_unavailable"
_SUPPORTED_QUERY_KEYS = frozenset({"since", "until", "user_id", "model", "runtime", "repo"})


def _no_store(response: Response) -> None:
    """A cached aggregate would outlive the usage it was read from."""
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/admin/agent/usage",
    dependencies=[Depends(_no_store), Depends(verify_admin_access)],
)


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
        cohort, rows = await queries.selection(
            since=since,
            until=until,
            user_id=user_id,
            model=model,
            runtime=runtime,
            repo=repo,
            max_runs=MAX_USAGE_RUNS,
            max_attempts=MAX_USAGE_ATTEMPTS,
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

    # Seconds of CPU work at the published bounds, so it leaves the event loop.
    response, size = await asyncio.to_thread(_summarize, cohort, rows, since, until)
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
    size += len(response.model_dump_json(include={"accounts", "provided_cost"}).encode())
    # Refused whole: trimming days or groups would answer a different question.
    if size > MAX_USAGE_RESPONSE_BYTES:
        raise usage_error(422, _TOO_LARGE, "Narrow the time range or add a user or model filter.")
    return response


def _summarize(
    cohort: list[dict[str, Any]], rows: list[dict[str, Any]], since: datetime, until: datetime
) -> tuple[AdminUsageResponse, int]:
    """Reduce one selection to its response and that response's size in bytes."""
    usage_by_job: dict[str, list[dict[str, Any]]] = {row["id"]: [] for row in cohort}
    for row in rows:
        usage_by_job[row["job_id"]].append(row)
    jobs = [{**row, "usage": usage_by_job[row["id"]]} for row in cohort]
    prepared = prepare_jobs(jobs, terminal_states=TERMINAL_STATES)

    response = AdminUsageResponse(
        summary=aggregate_prepared(prepared),
        days=days_breakdown(prepared, buckets=day_buckets(since=since, until=until)),
        by_user=breakdown(prepared, dimension="user_id"),
        by_model=breakdown(prepared, dimension="model"),
    )
    return response, len(response.model_dump_json().encode())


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
    )
    response.provided_cost = _provided_cost(rows, days, before_rows, before)


def _total(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The relay rows' sum, zero where it recorded nothing."""
    total = next((row for row in rows if row["level"] == "total"), None)
    return total or {"cost_microusd": 0, "requests": 0, "estimated_requests": 0}


def _provided_cost(
    rows: list[dict[str, Any]],
    days: tuple[date, date],
    before_rows: list[dict[str, Any]],
    before: tuple[date, date],
) -> AdminUsageProvidedCost:
    """Shape the relay's rows: their sum, each ranked account's and model's part, the days before."""
    total = _total(rows)
    previous = _total(before_rows)
    return AdminUsageProvidedCost(
        first_day=days[0],
        last_day=days[1],
        cost_microusd=int(total["cost_microusd"]),
        requests=int(total["requests"]),
        estimated_requests=int(total["estimated_requests"]),
        by_user={
            str(row["user_id"]): int(row["cost_microusd"]) for row in rows if row["level"] == "user"
        },
        by_model={
            str(row["model"]): int(row["cost_microusd"]) for row in rows if row["level"] == "model"
        },
        previous=AdminUsagePreviousCost(
            first_day=before[0],
            last_day=before[1],
            cost_microusd=int(previous["cost_microusd"]),
            requests=int(previous["requests"]),
        ),
    )
