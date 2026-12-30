"""The log that a host writes of its turn: what is told of the turn, read as records in one order.

Whatever is told is masked before it comes here, and nothing that goes wrong here costs the turn.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from cloud_agent_host.cli_events.stream_redaction import Row
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_shared.event_payloads import NUMBER_NOTICE, encode_event_payload
from cloud_agent_shared.storable_text import finite_json, storable_json
from cloud_agent_shared.trajectory.events.reader import EventReader
from cloud_agent_shared.trajectory.records import ATTEMPT, Note, write_record

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from cloud_agent_shared.trajectory.records import Record

logger = get_logger(__name__)


class TurnLog:
    """Turns what is told of one turn into the records of its log, each as an upload carries it."""

    def __init__(self, runtime: str) -> None:
        """Begin the log of a turn that ``runtime`` runs."""
        self._reader = EventReader(runtime)

    def event(self, row: Row) -> list[bytes]:
        """The records of one event. One whose time is not known happened now."""

        def read() -> None:
            # As JSON says it, cut to the size and the depth that are kept.
            text = encode_event_payload(row.payload).json
            payload = json.loads(text, parse_constant=lambda _number: NUMBER_NOTICE)
            at = row.occurred_at or datetime.now(UTC)
            self._reader.read_or_keep(Row(row.event_type, payload, at))

        return self._records_of(read)

    def resources(self, report: Mapping[str, Any]) -> list[bytes]:
        """The records of what the sandbox measured of the turn, its calls and its processes."""
        return self._records_of(lambda: self._reader.report(_told(report)))

    def member_window(self, summary: Mapping[str, Any]) -> list[bytes]:
        """The record of what the turn's part of a shared sandbox used so far."""

        def read() -> None:
            facts = {"member_window": _told(summary)}
            self._reader.records.append(Note(no=ATTEMPT, at=datetime.now(UTC), facts=facts))

        return self._records_of(read)

    def _records_of(self, read: Callable[[], None]) -> list[bytes]:
        try:
            read()
            return [_encoded(record) for record in self._reader.take()]
        except Exception:
            logger.exception("a part of the turn is left out of its log")
            self._reader.take()
            return []


def _told(measured: Mapping[str, Any]) -> Any:
    """What a sandbox measured, with nothing in it that JSON or the control plane cannot keep."""
    return finite_json(storable_json(dict(measured)))


def _encoded(record: Record) -> bytes:
    value = write_record(record)
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
