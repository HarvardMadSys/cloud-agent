"""The log that a host writes of its turn: what is told of the turn, read as records in one order.

Whatever is told is masked before it comes here, and nothing that goes wrong here costs the turn.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from cloud_agent_host.logging_utils import get_logger
from cloud_agent_shared.event_payloads import encode_event_payload
from cloud_agent_shared.trajectory.events.reader import EventReader
from cloud_agent_shared.trajectory.records import ATTEMPT, Note, write_record

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from cloud_agent_host.stream_redaction import Row

logger = get_logger(__name__)


class TurnLog:
    """Turns what is told of one turn into the records of its log, each as an upload carries it."""

    def __init__(self, runtime: str) -> None:
        """Begin the log of a turn that ``runtime`` runs."""
        self._reader = EventReader(runtime)

    def event(self, row: Row) -> list[bytes]:
        """The records of one event. One whose time is not known happened now."""

        def read() -> None:
            # As its JSON says it, cut to the size and the depth that are kept.
            payload = json.loads(encode_event_payload(row.payload).json)
            at = row.occurred_at or datetime.now(UTC)
            self._reader.read_or_keep(row._replace(payload=payload, occurred_at=at))

        return self._records_of(read)

    def resources(self, report: Mapping[str, Any]) -> list[bytes]:
        """The records of what the sandbox measured of the turn, its calls and its processes."""
        return self._records_of(lambda: self._reader.report(report))

    def member_window(self, summary: Mapping[str, Any]) -> list[bytes]:
        """The record of what the turn's part of a shared sandbox used so far."""
        note = Note(no=ATTEMPT, at=datetime.now(UTC), facts={"member_window": summary})
        return self._records_of(lambda: self._reader.records.append(note))

    def _records_of(self, read: Callable[[], None]) -> list[bytes]:
        try:
            read()
        except Exception:
            logger.exception("a part of the turn is left out of its log")
        return [
            json.dumps(
                write_record(record), ensure_ascii=False, separators=(",", ":"), allow_nan=False
            ).encode()
            for record in self._reader.take()
        ]
