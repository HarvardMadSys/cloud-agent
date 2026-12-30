"""Whether the logs that were made of events and reports say all that those say.

Each is made again and compared with the stored one. That happens in temporary tables, which hide
the stored ones from a connection that may write to nothing else. What the rules it is made by leave
out themselves is found by :mod:`cloud_agent.domain.lost_values`. It goes with
:mod:`cloud_agent.storage.repositories.trajectory_conversion`, which has those rules applied.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, NamedTuple

from cloud_agent.domain.lost_values import LostValues
from cloud_agent.storage._sql.trajectory import read_records, read_spans
from cloud_agent.storage.repositories.trajectory_conversion import (
    LACKS_SQL,
    NO_DATABASE,
    STORED_SQL,
    make_records,
)
from cloud_agent_shared.trajectory.records import End, Grow, Note, Open
from cloud_agent_shared.trajectory.spans import fold, grown

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Sequence

    import asyncpg

    from cloud_agent_shared.trajectory.records import Record

#: Attempts looked up at once.
_ATTEMPTS = 500

#: Every attempt that has an event or a report. Without an event it has no log.
_ATTEMPTS_SQL = f"""
    SELECT a.id, j.runtime, event.seq IS NULL AS without_events,
           CASE WHEN a.uploads IS NOT NULL THEN 'written by its host'
                WHEN a.status = 'running' THEN 'still running'
                WHEN {LACKS_SQL} THEN 'still to be made'
           END AS apart
    FROM agent_attempts a JOIN agent_jobs j ON j.id = a.job_id {STORED_SQL}
    WHERE a.id > $1 AND (event.seq IS NOT NULL OR report.attempt_id IS NOT NULL)
    ORDER BY a.id
    LIMIT $2
"""

_HIDE_SQL = "; ".join(
    f"CREATE TEMP TABLE {name} (LIKE {name} INCLUDING ALL) ON COMMIT DELETE ROWS"
    for name in ("agent_records", "agent_spans")
)

#: The fields of a span that say something of it. The others are places in its log.
_SPAN_FIELDS = ("kind", "name", "parent", "agent", "state", "started_at", "duration_ms", "clock")


type Outcome = Literal[
    "the same", "different", "still to be made", "still running", "written by its host"
]


class CheckedLog(NamedTuple):
    """An attempt that has events or a report, and how its log compares with them."""

    attempt_id: int
    #: Only the first two are compared. Of the last, the host kept no events.
    outcome: Outcome
    #: The spans that say something else, with their fields, and the values that no record has, by
    #: the type of the event and their path. What they say is not told.
    differences: list[str]


class PostgresTrajectoryCheck:
    """Compares the logs of ended attempts with what they were made of."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Share the existing pool, of which a check holds two connections."""
        self._pool = pool

    async def check_logs(self, *, after: int = 0) -> AsyncIterator[CheckedLog]:
        """Compare those of the attempts with an id past ``after``, in the order of their ids."""
        async with self._pool.acquire() as stored, self._pool.acquire() as again:
            try:
                await again.execute(_HIDE_SQL)
                while rows := await stored.fetch(_ATTEMPTS_SQL, after, _ATTEMPTS):
                    for row in rows:
                        after = row["id"]
                        yield await _checked(stored, again, row)
            finally:
                # The stored tables stay hidden from it, so nobody may get it from the pool.
                again.terminate()


async def _checked(stored: Any, again: Any, row: Any) -> CheckedLog:
    attempt_id, apart = row["id"], row["apart"]
    if apart is not None:
        return CheckedLog(attempt_id, apart, [])
    if row["without_events"]:
        return CheckedLog(attempt_id, "different", ["its report is in no log, as it has no event"])
    try:
        differences = await _differences(stored, again, attempt_id, row["runtime"])
    except NO_DATABASE:
        raise
    except Exception as error:
        # One that cannot be made must not keep the others from being compared.
        differences = [f"it cannot be made again: {type(error).__name__}"]
    return CheckedLog(attempt_id, "different" if differences else "the same", differences)


async def _differences(stored: Any, again: Any, attempt_id: int, runtime: str) -> list[str]:
    values = LostValues()
    async with again.transaction(readonly=True):
        await make_records(again, attempt_id, runtime, values.look)
        made = _said(await read_records(again, attempt_id))
    log = await read_records(stored, attempt_id)
    kept, spans, rows = _said(log), fold(log), await read_spans(stored, attempt_id)
    differences = [f"no record has {name} ({times})" for name, times in values.lost().items()]
    differences += [
        f"span {no}: its row is not what its records add up to"
        for no in sorted(spans.keys() | rows.keys())
        if rows.get(no) != spans.get(no)
    ]
    for no in sorted(made.keys() | kept.keys()):
        one, other = kept.get(no, {}), made.get(no, {})
        fields = sorted(
            name for name in one.keys() | other.keys() if one.get(name) != other.get(name)
        )
        if fields:
            kind = (other or one)["kind"]
            differences.append(f"span {no} ({kind}): {', '.join(fields)}")
    return differences


def _said(log: Sequence[tuple[int, Record]]) -> dict[int, dict[str, Any]]:
    """What the records say of each span, by its number and the name of the field."""
    spans = fold(log)
    said: dict[int, dict[str, Any]] = {
        no: {name: getattr(span, name) for name in _SPAN_FIELDS}
        | {f"facts.{name}": value for name, value in span.facts.items()}
        for no, span in spans.items()
    }
    pieces: dict[int, list[tuple[str, bool]]] = {}
    for place, record in log:
        span, fields = spans[record.no], said[record.no]
        match record:
            case Open() if span.opened == place:
                fields |= {"input": record.input, "output": record.output}
            case End() if span.ended == place:
                fields["output"] = record.output
            case Grow() if span.ended is None or place < span.ended:
                pieces.setdefault(record.no, []).append((record.text, record.reset))
                continue
            case Note():
                pass
            case _:
                continue
        fields |= {f"data.{name}": value for name, value in record.data.items()}
    for no, told in pieces.items():
        if said[no].get("output") is None:
            said[no]["output"] = grown(told)
    return said
