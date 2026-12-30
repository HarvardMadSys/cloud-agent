"""Sums over the turns of a range, from what the agents reported and the model relay recorded.

What an attempt reported is in its totals, so one statement adds up any range. The statements are
module constants, or made from a closed set of keys, so that a plan review exercises what the
routes run.
"""

from __future__ import annotations

from functools import cache
from typing import TYPE_CHECKING, Any, Final

from cloud_agent.domain.execution import TERMINAL_STATES
from cloud_agent.domain.usage_sums import (
    AdminUsageAggregate,
    SummedUsage,
    UsageKey,
    UsageQueryUnavailable,
    UsageSelection,
)
from cloud_agent.storage._sql.admin_workplace import works_in_sql
from cloud_agent.storage._sql.attempt_totals import JOIN_TOTALS_SQL
from cloud_agent.storage.repositories.admin._common import read_view

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import date

    import asyncpg

    from cloud_agent.domain.usage_sums import BucketSize

#: How long the sum over a range may take. One over 20,000 turns takes 100 ms.
_SUMS_TIMEOUT: Final = "30s"

#: Each metric, and the count of an attempt's totals that it sums.
_METRICS: Final = {
    "tokens_in": "prompt_tokens",
    "tokens_out": "output_tokens",
    "cache_read": "cache_read_tokens",
    "cache_write": "cache_write_tokens",
    "reasoning": "reasoning_tokens",
}
#: Identities are whole: shortened, two models could become one, and a link that filters by one
#: would match nothing.
_KEYS: Final[Mapping[UsageKey, str]] = {
    "user_id": "NULLIF(j.user_id, '')",
    "model": "NULLIF(j.model, '')",
    "bucket": "DATE_TRUNC($9, j.created_at AT TIME ZONE 'UTC')::date::text",
    "thread_id": "j.thread_id",
}


@cache
def _sums_sql(by: tuple[UsageKey, ...]) -> str:
    """The turns created in ``[$1, $2)`` that match, summed in all and by each of ``by``.

    ``ungrouped`` has a bit for each key, the first one highest, that is not the row's.
    """
    keys = ", ".join(by)
    return f"""
        WITH turns AS (
            SELECT {", ".join(f"{_KEYS[key]} AS {key}" for key in _KEYS)},
                   j.state = ANY($8::text[]) AS ended,
                   COUNT(a.id) AS attempts,
                   COUNT(*) FILTER (WHERE COALESCE(totals.input_tokens, {
        ", ".join(f"totals.{count}" for count in _METRICS.values())
    }) IS NOT NULL) AS reports,
                   {
        ", ".join(
            f"SUM(totals.{count}) AS {metric}, COUNT(totals.{count}) AS {metric}_known"
            for metric, count in _METRICS.items()
        )
    }
            FROM agent_jobs j
            JOIN agent_threads t ON t.id = j.thread_id
            LEFT JOIN agent_attempts a ON a.job_id = j.id
            {JOIN_TOTALS_SQL}
            WHERE j.created_at >= $1 AND j.created_at < $2
              AND j.fork_source_job_id IS NULL
              AND ($3::text IS NULL OR j.user_id = $3)
              AND ($4::text IS NULL OR j.model = $4)
              AND ($5::text IS NULL OR j.runtime = $5)
              AND {works_in_sql("$6")}
              AND ($7::text[] IS NULL OR j.thread_id = ANY($7::text[]))
            GROUP BY j.id
        )
        SELECT GROUPING({keys}) AS ungrouped, {keys},
               COUNT(*) AS turns,
               COUNT(*) FILTER (WHERE NOT ended) AS active,
               COUNT(*) FILTER (WHERE reports = 0 AND NOT ended) AS pending,
               COUNT(*) FILTER (WHERE reports = 0 AND ended) AS unavailable,
               COUNT(*) FILTER (WHERE reports > 0 AND reports < attempts AND ended) AS partial,
               SUM(reports)::bigint AS reports,
               {
        ", ".join(
            f"SUM({metric}) AS {metric}, SUM({metric}_known)::bigint AS {metric}_known"
            for metric in _METRICS
        )
    }
        FROM turns
        GROUP BY GROUPING SETS ((), {", ".join(f"({key})" for key in by)})
    """


#: The two states People shows for each account a user breakdown names.
_ACCOUNT_STATES_SQL = """
    SELECT a.id, a.status, m.status AS admission
    FROM agent_local_accounts a
    JOIN agent_local_admissions m ON m.account_id = a.id
    WHERE a.id = ANY($1::text[])
"""

#: The relay's record of provided-model requests over whole UTC days ``[$1, $2]``, narrowed by
#: account ``$3`` and model ``$4``: their sum, and the part for each account of ``$5``, each model
#: of ``$6`` and, where ``$7`` asks, each day.
#:
#: The relay records a request of a model without a price at no cost, not that it had none. So
#: ``unpriced_requests`` are those recorded at no cost whose connection still lists the model and
#: has no price for it. Left out, because their record cannot tell: a model whose price came
#: later, and one taken off its connection, whose prices went with it.
_PROVIDED_COST_SQL = """
    SELECT CASE GROUPING(u.user_id, u.model, u.day)
               WHEN 7 THEN 'total' WHEN 3 THEN 'user' WHEN 5 THEN 'model' ELSE 'day' END AS level,
           u.user_id,
           u.model,
           u.day,
           COALESCE(SUM(u.cost_microusd), 0)::bigint AS cost_microusd,
           COALESCE(SUM(u.requests), 0)::bigint AS requests,
           COALESCE(SUM(u.estimated_requests), 0)::bigint AS estimated_requests,
           COALESCE(SUM(u.requests) FILTER (
               WHERE u.cost_microusd = 0 AND u.model = ANY(c.models)
                 AND (l.input_price IS NULL OR l.output_price IS NULL)
           ), 0)::bigint AS unpriced_requests
    FROM agent_operator_model_usage u
    LEFT JOIN agent_operator_model_connections c ON c.id = u.operator_connection_id
    LEFT JOIN agent_operator_model_limits l
           ON l.operator_connection_id = u.operator_connection_id AND l.model = u.model
    WHERE u.day BETWEEN $1 AND $2 AND u.requests > 0
      AND ($3::text IS NULL OR u.user_id = $3)
      AND ($4::text IS NULL OR u.model = $4)
    GROUP BY GROUPING SETS ((), (u.user_id), (u.model), (u.day))
    HAVING GROUPING(u.user_id, u.model, u.day) = 7
        OR (GROUPING(u.user_id) = 0 AND u.user_id = ANY($5::text[]))
        OR (GROUPING(u.model) = 0 AND u.model = ANY($6::text[]))
        OR (GROUPING(u.day) = 0 AND $7::boolean)
"""


class PostgresAdminUsageQueries:
    """Read-only sums over what the agents reported and what the model relay recorded.

    Nothing here is fenced by ownership: its routes require an Agent administrator, except that
    an owner's route sums the turns of that owner.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Reuse the pool the rest of the control plane already holds."""
        self._pool = pool

    async def sums(
        self,
        selection: UsageSelection,
        *,
        by: Sequence[UsageKey],
        bucket: BucketSize = "day",
    ) -> SummedUsage:
        """Sum what the agents of the selected turns reported, in all and by one key or more.

        A Fork's copied turns are left out: they ran, and count, where they were copied from.

        One statement reads it all, so no turn counts as running with usage from after its end.

        Raises:
            UsageQueryUnavailable: If the read fails or exceeds its timeout.
        """
        try:
            async with read_view(self._pool) as conn:
                await conn.execute(f"SET LOCAL statement_timeout = '{_SUMS_TIMEOUT}'")
                rows = await conn.fetch(
                    _sums_sql(tuple(by)),
                    selection.since,
                    selection.until,
                    selection.user_id,
                    selection.model,
                    selection.runtime,
                    selection.repo,
                    selection.thread_ids,
                    list(TERMINAL_STATES),
                    bucket,
                )
        except Exception as error:
            raise UsageQueryUnavailable from error
        everything = 2 ** len(by) - 1
        keys = {everything - 2**place: key for place, key in enumerate(reversed(by))}
        total = AdminUsageAggregate(run_count=0)
        sums: dict[UsageKey, dict[str | None, AdminUsageAggregate]] = {key: {} for key in by}
        for row in rows:
            if row["ungrouped"] == everything:
                total = _aggregate(row)
            else:
                key = keys[row["ungrouped"]]
                sums[key][row[key]] = _aggregate(row)
        return SummedUsage(total=total, by=sums)

    async def account_states(self, account_ids: list[str]) -> dict[str, tuple[str, str]]:
        """Each listed account's state and application state, as People shows them.

        An id with no account is absent: an owner may be gone, or not a local
        account at all.

        Raises:
            UsageQueryUnavailable: If the read fails or exceeds its timeout.
        """
        if not account_ids:
            return {}
        try:
            async with read_view(self._pool) as conn:
                rows = await conn.fetch(_ACCOUNT_STATES_SQL, account_ids)
        except Exception as error:
            raise UsageQueryUnavailable from error
        return {str(row["id"]): (str(row["status"]), str(row["admission"])) for row in rows}

    async def provided_cost(
        self,
        *,
        first_day: date,
        last_day: date,
        user_id: str | None,
        model: str | None,
        user_ids: list[str],
        models: list[str],
        by_day: bool,
    ) -> list[dict[str, Any]]:
        """What the model relay recorded for provided models over ``[first_day, last_day]``.

        One row adds up every request the relay recorded on those UTC days
        that matches ``user_id`` and ``model`` (``level`` ``"total"``). Then
        one row per account of ``user_ids`` (``"user"``) and one per model of
        ``models`` (``"model"``) among them, and with ``by_day`` one per day
        that has a request (``"day"``). Each row has ``level``, ``user_id``,
        ``model``, ``day``, ``cost_microusd``, ``requests``,
        ``estimated_requests`` and ``unpriced_requests``: the requests recorded
        at no cost, of a model its connection still lists without a price.

        Raises:
            UsageQueryUnavailable: If the read fails or exceeds its timeout.
        """
        try:
            async with read_view(self._pool) as conn:
                rows = await conn.fetch(
                    _PROVIDED_COST_SQL,
                    first_day,
                    last_day,
                    user_id,
                    model,
                    user_ids,
                    models,
                    by_day,
                )
        except Exception as error:
            raise UsageQueryUnavailable from error
        return [dict(row) for row in rows]


def _aggregate(row: Any) -> AdminUsageAggregate:
    """One group's sums. A metric that no attempt reported is None."""
    reports = row["reports"] or 0
    few = {status: row[status] for status in ("partial", "pending", "unavailable")}
    return AdminUsageAggregate.model_validate(
        {
            "run_count": row["turns"],
            "active_runs": row["active"],
            "status_counts": {"available": row["turns"] - sum(few.values()), **few},
            "totals": {
                metric: None if row[metric] is None else int(row[metric]) for metric in _METRICS
            }
            if reports
            else None,
            "unknown_rows": {metric: reports - row[f"{metric}_known"] for metric in _METRICS}
            if reports
            else None,
        }
    )
