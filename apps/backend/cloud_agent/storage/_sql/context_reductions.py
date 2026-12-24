"""Context profiles of running attempts, kept part-way between reads.

The Context view asks again every few seconds while a turn runs, and each time the turn has
new events. A kept reduction lets the next read fold only those. It is held in this process's
memory: another process, or this one after a restart, reads the attempt from its first event.
"""

from __future__ import annotations

import io
import pickle
from collections import OrderedDict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, override

from cloud_agent.storage._sql.rows import load_json

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent.context.context_profile import ContextProfileAccumulator

#: Bytes all kept reductions may take together; past it the longest unread go first.
MAX_KEPT_BYTES = 64 * 1024 * 1024
#: Bytes one may take, some 8,000 requests; a longer attempt is read from its first event.
#: Pickling this much holds up the event loop for some 15 ms each way, and would from a thread
#: too: it keeps the interpreter lock.
MAX_ATTEMPT_BYTES = 1024 * 1024

#: The events of attempt ``$1`` up to ``$2`` as :attr:`ContextReduction.covered` counts them.
COVERED_SQL = """
    /* context_profile_covered */
    SELECT count(*) AS events, COALESCE(sum(e.id), 0)::bigint AS ids,
           COALESCE(sum(e.xmin::text::bigint), 0)::bigint AS writes
    FROM agent_job_events e
    WHERE e.attempt_id = $1 AND e.seq <= $2
"""


@dataclass
class ContextReduction:
    """One attempt's profile as far as its events were read, and which events those were."""

    accumulator: ContextProfileAccumulator
    #: The newest event read; None before the first.
    seq: int | None = None
    #: How many events were read, and the sums of their ids and of the transactions that wrote
    #: them. Removing an event, adding one before ``seq`` or writing one again changes them.
    covered: tuple[int, int, int] = (0, 0, 0)

    def fold(self, rows: Sequence[Any]) -> None:
        """Add the next page of stored events, in sequence order."""
        self.accumulator.extend({**dict(row), "payload": load_json(row["payload"])} for row in rows)
        page_end = int(rows[-1]["seq"])
        if self.seq is not None and page_end <= self.seq:
            raise RuntimeError("context profile event cursor did not advance")
        self.seq = page_end
        events, ids, writes = self.covered
        self.covered = (
            events + len(rows),
            ids + sum(int(row["id"]) for row in rows),
            writes + sum(int(row["written_by"]) for row in rows),
        )


class _TooLarge(Exception):
    """The reduction being pickled takes more bytes than one may."""


class _Limited(io.BytesIO):
    """Stops the pickling at the limit, not after the whole of a large reduction."""

    def __init__(self, limit: int) -> None:
        super().__init__()
        self._limit = limit

    @override
    def write(self, data: Any, /) -> int:
        if self.tell() + len(data) > self._limit:
            raise _TooLarge
        return super().write(data)


class KeptReductions:
    """Reductions by attempt, within a number of bytes.

    Each is kept as bytes, so its size is known, and a read folds a copy of its own: one that
    fails, is cancelled or runs beside another leaves what is kept as it was.
    """

    def __init__(
        self, max_bytes: int = MAX_KEPT_BYTES, *, max_attempt_bytes: int = MAX_ATTEMPT_BYTES
    ) -> None:
        """Start with nothing kept."""
        self._max_bytes = max_bytes
        self._max_attempt_bytes = min(max_attempt_bytes, max_bytes)
        self._kept: OrderedDict[int, bytes] = OrderedDict()
        self.size = 0

    def load(self, attempt_id: int) -> ContextReduction | None:
        """A copy of the attempt's kept reduction, to fold further."""
        data = self._kept.get(attempt_id)
        if data is None:
            return None
        self._kept.move_to_end(attempt_id)
        reduction: ContextReduction = pickle.loads(data)
        return reduction

    def keep(self, reduction: ContextReduction) -> None:
        """Keep the reduction as it is now, in place of the attempt's earlier one.

        Before its ``finish()``, which writes the model's window into the requests.
        """
        attempt_id = reduction.accumulator.attempt_id
        self.drop(attempt_id)
        out = _Limited(self._max_attempt_bytes)
        try:
            pickle.dump(reduction, out, protocol=pickle.HIGHEST_PROTOCOL)
        except _TooLarge:
            return
        data = out.getvalue()
        self._kept[attempt_id] = data
        self.size += len(data)
        while self.size > self._max_bytes:
            self.size -= len(self._kept.popitem(last=False)[1])

    def drop(self, attempt_id: int) -> None:
        """Forget the attempt's reduction, if one is kept."""
        self.size -= len(self._kept.pop(attempt_id, b""))
