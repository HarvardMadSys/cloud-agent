"""A member's request-meter records, read from its CLI's stderr and reported per turn.

The member's loopback service writes them (:mod:`cloud_agent_shared.request_prefix`).
:class:`PrefixRecords` takes those lines out of the diagnostic stderr, so they never push a
real error out of its tail. :class:`TurnPrefixes` reports each prefix once per turn.

Bounded and best effort: an unusable record is counted and dropped, and never fails a turn.
"""

from __future__ import annotations

import threading
from collections import OrderedDict, deque
from typing import Any

from cloud_agent_host.harness_event import HarnessEvent
from cloud_agent_shared.request_prefix import MAX_RECORD_BYTES, RECORD_MARKER, read_record

#: ``runtimes.events.LIFECYCLE``, which would be a circular import.
LIFECYCLE = "lifecycle"

MAX_PENDING_RECORDS = 64
MAX_KNOWN_PREFIXES = 256
MAX_TURN_PREFIXES = 20
PREFIX_PHASE = "request_prefix"


class PrefixRecords:
    """One member CLI's stderr, split into its meter's records and everything else."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending: deque[dict[str, Any]] = deque()
        self._known: OrderedDict[str, dict[str, Any]] = OrderedDict()
        #: An unterminated line that may be a record.
        self._partial = ""
        #: Inside a line that is not one: the rest of it is diagnostic.
        self._in_text = False
        self.dropped = 0

    def feed(self, chunk: str) -> str:
        """Take the records out of one stderr chunk; the diagnostic text that is left."""
        text: list[str] = []
        data, self._partial = self._partial + chunk, ""
        while data:
            if self._in_text:
                end = data.find("\n")
                if end < 0:
                    text.append(data)
                    break
                text.append(data[: end + 1])
                data, self._in_text = data[end + 1 :], False
                continue
            if not (data.startswith(RECORD_MARKER) or RECORD_MARKER.startswith(data)):
                self._in_text = True
                continue
            end = data.find("\n")
            if end < 0:
                if len(data.encode("utf-8", "replace")) > MAX_RECORD_BYTES:
                    # Too long for a record: it is the CLI's.
                    text.append(data)
                    self._in_text = True
                else:
                    self._partial = data
                break
            self._record(data[:end])
            data = data[end + 1 :]
        return "".join(text)

    def _record(self, line: str) -> None:
        record = read_record(line)
        with self._lock:
            if record is not None and record.get("repeat"):
                record = self._known.get(record["fp"])
            elif record is not None:
                self._known[record["fp"]] = record
                if len(self._known) > MAX_KNOWN_PREFIXES:
                    self._known.popitem(last=False)
            if record is None or len(self._pending) >= MAX_PENDING_RECORDS:
                self.dropped += 1
                return
            self._pending.append(record)

    def take(self) -> list[dict[str, Any]]:
        """Every record read since the last call, oldest first."""
        with self._lock:
            records = list(self._pending)
            self._pending.clear()
        return records


class TurnPrefixes:
    """Each prefix one turn's requests sent, reported the first time the turn sends it."""

    def __init__(self) -> None:
        self._reported: set[str] = set()

    def events(self, records: list[dict[str, Any]]) -> list[HarnessEvent]:
        """The lifecycle events for the prefixes among ``records`` this turn has not reported."""
        events = []
        for record in records:
            if record["fp"] in self._reported or len(self._reported) >= MAX_TURN_PREFIXES:
                continue
            self._reported.add(record["fp"])
            events.append(HarnessEvent(LIFECYCLE, {"phase": PREFIX_PHASE, "prefix": dict(record)}))
        return events
