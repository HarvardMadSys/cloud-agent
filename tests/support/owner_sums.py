"""Every owner's sums, as ``AdminUsageQueries.owner_sums`` hands them out, for fake stores."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.domain.execution import TERMINAL_STATES
from cloud_agent.usage.admin_usage import grouped_aggregates, prepare_jobs

if TYPE_CHECKING:
    from collections.abc import Iterator


def owner_rows(jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One row per owner of ``jobs``, each job carrying its attempts under ``usage``."""
    prepared = prepare_jobs(jobs, terminal_states=TERMINAL_STATES)
    owners = grouped_aggregates(prepared, lambda row: row["user_id"])
    return [{"user_id": owner, **usage.model_dump()} for owner, usage in owners.items()]


def owner_parts(
    summed: list[dict[str, Any]], unsummed: list[dict[str, Any]], *, max_runs: int
) -> Iterator[tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]]:
    """The owners' rows of ``summed``, then ``unsummed`` in batches of ``max_runs``."""
    yield owner_rows(summed), [], []
    for offset in range(0, len(unsummed), max_runs):
        batch = unsummed[offset : offset + max_runs]
        yield (
            [],
            [{key: value for key, value in job.items() if key != "usage"} for job in batch],
            [row for job in batch for row in job["usage"]],
        )
