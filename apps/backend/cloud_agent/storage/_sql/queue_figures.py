"""The figures each queue in the database reports, and what they count.

A queue here is a table whose rows a pass claims, works on, and puts back when the work fails.
Beside its claim, each queue's module lists the rows that wait and the rows that were given up,
with the conditions the claim itself uses:

- a row **waits** if the claim would take it now or later;
- it is **due** if the claim would take it now. Its age counts from the time the work itself names:
  its schedule, its next try, or the end of the last claim. So it includes time in which something
  else held the work back, such as another operation on the server or its owner's limit;
- it was **given up** if no pass goes on with its work unless a person asks again.

A row that somebody works on, under a claim that still holds, neither waits nor is due. A Fork can
be given up while the request that gave it up still holds it, and counts as given up from then on.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from cloud_agent.domain.metrics import BackgroundQueue


def queue_figures_sql(queue: BackgroundQueue, rows: str) -> str:
    """SQL: one row with the figures of ``queue``, zeros when it is empty.

    Args:
        queue: The name the figures are reported under.
        rows: A query with one row for each that waits or was given up. ``due_since`` is when its
            age begins, NULL while it is not due, and ``given_up`` whether it was given up. It must
            reach both kinds through an index, since the finished rows of a queue are kept.
    """
    return f"""
    SELECT '{queue}' AS queue,
           COUNT(*) FILTER (WHERE NOT given_up) AS waiting,
           COALESCE(EXTRACT(EPOCH FROM
               clock_timestamp() - MIN(due_since) FILTER (WHERE NOT given_up)
           ), 0)::float8 AS oldest_due_age_s,
           COUNT(*) FILTER (WHERE given_up) AS given_up
    FROM ({rows}) kept"""
