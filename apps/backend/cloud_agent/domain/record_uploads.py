"""What a host tells of the turn it runs, one upload after another."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from cloud_agent_shared.trajectory.records import ATTEMPT, InvalidRecordError, read_record

if TYPE_CHECKING:
    from collections.abc import Iterable

    from cloud_agent_shared.trajectory.records import Record

#: The facts that say what a model call cost.
_COSTS: Final = frozenset({"input_tokens", "output_tokens"})


@dataclass(frozen=True, slots=True, kw_only=True)
class RecordUpload:
    """Records in the order they were made, and what the control plane acts on.

    It acts on nothing that a record says of the turn's state: a record tells what an agent did, and
    the rest is what the host itself knows.
    """

    #: Uploads are counted from 1 in the order they are sent. One that is sent again has its number.
    number: int
    records: tuple[Record, ...] = ()
    #: What came in a record's place and is none, as it came.
    unread: tuple[Any, ...] = ()
    #: The prompt was handed to the agent.
    prompt_delivered: bool = False
    #: Whether the turn waits for its owner to sign in. None: as before.
    waiting_for_sign_in: bool | None = None

    @property
    def tells_costs(self) -> bool:
        """Whether a record says what a model call cost."""
        return any(not _COSTS.isdisjoint(getattr(record, "facts", ())) for record in self.records)


def read_records(values: Iterable[Any]) -> tuple[tuple[Record, ...], tuple[Any, ...]]:
    """The records among ``values``, parsed from JSON, and those that are none a host can write.

    One of these costs the log itself alone, and not the others of its upload. The spans below 0 are
    the control plane's own.
    """
    records: list[Record] = []
    unread: list[Any] = []
    for value in values:
        try:
            record = read_record(value)
        except InvalidRecordError:
            unread.append(value)
            continue
        if record.no < ATTEMPT:
            unread.append(value)
        else:
            records.append(record)
    return tuple(records), tuple(unread)
