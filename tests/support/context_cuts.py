"""An attempt's context profile, built in one go and across every cut between two events."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.context.context_profile import ContextProfileAccumulator
from cloud_agent.storage._sql.context_reductions import ContextReduction, KeptReductions

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

#: Attempts up to this long are cut at every position, longer ones at this many.
MAX_CUTS = 120


def rows_of(events: Iterable[tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
    """``(event_type, payload)`` pairs as the rows a refresh reads."""
    return [
        {"id": seq, "seq": seq, "written_by": 1, "event_type": kind, "payload": payload}
        for seq, (kind, payload) in enumerate(events, start=1)
    ]


def _whole(rows: list[Any], attempt_id: int, job_id: str) -> dict[str, Any]:
    accumulator = ContextProfileAccumulator(attempt_id=attempt_id, job_id=job_id)
    accumulator.extend(rows)
    return accumulator.finish()


def profile_at_every_cut(
    rows: Iterable[Mapping[str, Any]], *, attempt_id: int = 1, job_id: str = "job"
) -> dict[str, Any]:
    """The profile of ``rows`` read at once, after checking that no way to read them changes it.

    Read as a view that polls does, with a poll at each cut, every poll answers what one read of
    the events so far does. And from each cut the rest in one read ends at the same profile.
    """
    rows = [{"id": row["seq"], "written_by": 1, **row} for row in rows]
    whole = _whole(rows, attempt_id, job_id)
    step = max(1, len(rows) // MAX_CUTS)
    kept = KeptReductions()
    kept.keep(ContextReduction(ContextProfileAccumulator(attempt_id=attempt_id, job_id=job_id)))
    for cut in range(0, len(rows), step):
        rest = kept.load(attempt_id)
        assert rest is not None
        rest.fold(rows[cut:])
        assert rest.accumulator.finish() == whole, f"cut after {cut} events"
        poll = kept.load(attempt_id)
        assert poll is not None
        poll.fold(rows[cut : cut + step])
        kept.keep(poll)
        so_far = _whole(rows[: cut + step], attempt_id, job_id)
        assert poll.accumulator.finish() == so_far, f"poll after {cut + step} events"
    return whole
