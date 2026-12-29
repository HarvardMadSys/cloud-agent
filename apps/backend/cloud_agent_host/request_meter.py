"""A member's request-meter records, read from its CLI's stderr and reported per turn.

The member's loopback service writes them: one per model request as it is sent, with the size of
its prefix (:mod:`cloud_agent_shared.request_prefix`), and one as it ends
(:mod:`cloud_agent_shared.model_request`). :class:`MeterRecords` takes those lines out of the
diagnostic stderr, so they never push a real error out of its tail. :class:`TurnMeter` turns them
into the turn's events: each prefix once, and every request.

Bounded and best effort: an unusable record is dropped, and never fails a turn.
"""

from __future__ import annotations

import threading
import time
from collections import Counter, OrderedDict, deque
from dataclasses import dataclass
from typing import Any, Literal

from cloud_agent_host.harness_event import HarnessEvent
from cloud_agent_shared.model_request import MODEL_REQUEST, REQUEST_MARKER, read_model_request
from cloud_agent_shared.request_prefix import MAX_RECORD_BYTES, RECORD_MARKER, read_record

#: ``runtimes.events.LIFECYCLE``, which would be a circular import.
LIFECYCLE = "lifecycle"

#: Prefix records waiting for the turn to read them. A repeated one says nothing new.
MAX_PENDING_PREFIXES = 256
MAX_KNOWN_PREFIXES = 256
MAX_TURN_PREFIXES = 20
#: As many requests can wait as a turn keeps, and one more, which makes the turn say so.
MAX_TURN_REQUESTS = 2000
#: Said once, in place of the first request past the limit.
REQUESTS_CUT_PHASE = "model_requests_cut"
PREFIX_PHASE = "request_prefix"
_MARKERS = (RECORD_MARKER, REQUEST_MARKER)


@dataclass(frozen=True)
class MeterRecord:
    """One record, and when it arrived on the host's monotonic clock."""

    kind: Literal["prefix", "request"]
    value: dict[str, Any]
    mono: float


class MeterRecords:
    """One member CLI's stderr, split into its meter's records and everything else."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending: deque[MeterRecord] = deque()
        self._waiting: Counter[str] = Counter()
        self._known: OrderedDict[str, dict[str, Any]] = OrderedDict()
        #: An unterminated line that may be a record.
        self._partial = ""
        #: Inside a line that is not one: the rest of it is diagnostic.
        self._in_text = False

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
            if not any(data.startswith(m) or m.startswith(data) for m in _MARKERS):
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
        mono = time.monotonic()
        if line.startswith(REQUEST_MARKER):
            request = read_model_request(line)
            with self._lock:
                if request is not None:
                    self._keep(MeterRecord("request", request, mono))
            return
        record = read_record(line)
        with self._lock:
            if record is not None and record.get("repeat"):
                record = self._known.get(record["fp"])
            elif record is not None:
                self._known[record["fp"]] = record
                if len(self._known) > MAX_KNOWN_PREFIXES:
                    self._known.popitem(last=False)
            if record is not None:
                self._keep(MeterRecord("prefix", record, mono))

    def _keep(self, record: MeterRecord) -> None:
        most = MAX_TURN_REQUESTS + 1 if record.kind == "request" else MAX_PENDING_PREFIXES
        if self._waiting[record.kind] < most:
            self._waiting[record.kind] += 1
            self._pending.append(record)

    def take(self) -> list[MeterRecord]:
        """Every record read since the last call, oldest first."""
        with self._lock:
            records = list(self._pending)
            self._pending.clear()
            self._waiting.clear()
        return records


class TurnMeter:
    """One turn's events from its records: each prefix once, and every model request."""

    def __init__(self) -> None:
        self._prefixes: set[str] = set()
        self._requests = 0

    def events(self, records: list[MeterRecord]) -> list[HarnessEvent]:
        """The events for ``records``, each at the time its record arrived."""
        return [event for record in records if (event := self._event(record)) is not None]

    def _event(self, record: MeterRecord) -> HarnessEvent | None:
        if record.kind == "request":
            self._requests += 1
            if self._requests > MAX_TURN_REQUESTS + 1:
                return None
            if self._requests > MAX_TURN_REQUESTS:
                cut = {"phase": REQUESTS_CUT_PHASE, "kept": MAX_TURN_REQUESTS}
                return HarnessEvent(LIFECYCLE, cut, mono=record.mono)
            return HarnessEvent(MODEL_REQUEST, dict(record.value), mono=record.mono)
        fingerprint = record.value["fp"]
        if fingerprint in self._prefixes or len(self._prefixes) >= MAX_TURN_PREFIXES:
            return None
        self._prefixes.add(fingerprint)
        payload = {"phase": PREFIX_PHASE, "prefix": dict(record.value)}
        return HarnessEvent(LIFECYCLE, payload, mono=record.mono)
