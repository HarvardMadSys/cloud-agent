"""Whether the logs that were made of events and reports say all that those say.

Each is made again and compared with the stored one. That happens in temporary tables, which hide
the stored ones from a connection that may write to nothing else. It goes with
:mod:`cloud_agent.storage.repositories.trajectory_conversion`, whose rules it makes the logs by.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, NamedTuple

from cloud_agent.storage._sql.trajectory import read_records, read_spans
from cloud_agent.storage.repositories.trajectory_conversion import (
    LACKS_SQL,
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

_ENDED_SQL = f"""
    SELECT a.id, j.runtime, {LACKS_SQL} AS lacks
    FROM agent_attempts a JOIN agent_jobs j ON j.id = a.job_id {STORED_SQL}
    WHERE a.id > $1 AND a.status <> 'running' AND a.uploads IS NULL
    ORDER BY a.id
    LIMIT $2
"""

_HIDE_SQL = "; ".join(
    f"CREATE TEMP TABLE {name} (LIKE {name} INCLUDING ALL) ON COMMIT DELETE ROWS"
    for name in ("agent_records", "agent_spans")
)

#: The fields of a span that say something of it. The others are places in its log.
_SPAN_FIELDS = ("kind", "name", "parent", "agent", "state", "started_at", "duration_ms", "clock")


class CheckedLog(NamedTuple):
    """An ended attempt that has events, and how its log compares with them."""

    attempt_id: int
    #: Whether the log is whole. One that is not is still to be made.
    whole: bool
    #: The events that leave no record, and the spans that say something else, with their fields.
    #: What they say is not told.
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
                while rows := await stored.fetch(_ENDED_SQL, after, _ATTEMPTS):
                    for row in rows:
                        after, lacks = row["id"], row["lacks"]
                        differences = (
                            []
                            if lacks
                            else await _differences(stored, again, after, row["runtime"])
                        )
                        yield CheckedLog(after, whole=not lacks, differences=differences)
            finally:
                # The stored tables stay hidden from it, so nobody may get it from the pool.
                again.terminate()


async def _differences(stored: Any, again: Any, attempt_id: int, runtime: str) -> list[str]:
    async with again.transaction(readonly=True):
        silent = await make_records(again, attempt_id, runtime)
        made = _said(await read_records(again, attempt_id))
    log = await read_records(stored, attempt_id)
    kept, spans = _said(log), fold(log)
    differences = [f"event {seq}: it leaves no record" for seq in silent]
    differences += [
        f"span {no}: its row is not what its records add up to"
        for no, span in (await read_spans(stored, attempt_id)).items()
        if span != spans.get(no)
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
