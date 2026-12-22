"""Publish frozen records through a bounded background queue."""

from __future__ import annotations

import atexit
import contextlib
import json
import logging
import os
import queue
import threading
from typing import Any

from .clock import clock
from .schema import ENV_PROFILING_SINK, SINK_QUEUE_MAX

logger = logging.getLogger("cloud_agent_shared.operation_profiling")


class _Exporter:
    """Log and append records on a daemon thread, so the measured attempt never waits.

    A full queue drops records and counts them.
    """

    def __init__(self, *, maxsize: int = SINK_QUEUE_MAX) -> None:
        self.dropped = 0
        #: Set when the thread could not start: the process runs on without measurements.
        self.disabled = False
        self._queue: queue.Queue[tuple[str, str | None] | None] = queue.Queue(maxsize=maxsize)
        self._lock = threading.Lock()
        self._pending = 0
        self._closing = False
        self._warned = False
        self._drops_reported = False
        self._thread = threading.Thread(
            target=self._run, name="operation-profile-sink", daemon=True
        )
        try:
            self._thread.start()
        except Exception as exc:
            # A thread limit must not fail the work being measured.
            self.disabled = True
            self._closing = True
            logger.warning(
                "operation profiling could not start its exporter (%s); "
                "measurements will be dropped",
                exc,
            )
            return
        atexit.register(self.close)

    def offer(self, line: str, sink: str | None) -> None:
        """Queue one record. Never blocks and never raises."""
        with self._lock:
            if self._closing:
                if self.disabled:
                    self.dropped += 1
                return
            self._pending += 1
        try:
            self._queue.put_nowait((line, sink))
        except queue.Full:
            with self._lock:
                self._pending -= 1
                self.dropped += 1

    def _run(self) -> None:
        while True:
            item = self._queue.get()
            try:
                if item is None:
                    return
                line, sink = item
                self._publish(line, sink)
            finally:
                with self._lock:
                    self._pending -= 1

    def _publish(self, line: str, sink: str | None) -> None:
        """Log one record and, when configured, append it to the sink."""
        logger.info("agent_operation_profile %s", line)
        if not sink:
            return
        try:
            with open(sink, "a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError as exc:
            with self._lock:
                first = not self._warned
                self._warned = True
            if first:
                logger.warning("operation profiling sink %s is unavailable (%s)", sink, exc)

    def flush(self, timeout: float = 2.0) -> None:
        """Wait until queued records are published, or the timeout expires."""
        if self.disabled:
            return
        deadline = clock().monotonic() + timeout
        while clock().monotonic() < deadline:
            with self._lock:
                if self._pending <= 0:
                    return
            clock().sleep(0.005)

    def close(self, timeout: float = 2.0) -> None:
        """Drain, stop the exporter thread, and report anything it dropped."""
        with self._lock:
            self._closing = True
        self.flush(timeout)
        if self.disabled:
            return
        with contextlib.suppress(queue.Full):
            self._queue.put_nowait(None)
        self._thread.join(timeout=timeout)
        with self._lock:
            report, self._drops_reported = self.dropped > 0 and not self._drops_reported, True
            dropped = self.dropped
        if report:
            logger.warning("operation profiling exporter dropped %d record(s)", dropped)


_EXPORT_LOCK = threading.Lock()


_EXPORTER: _Exporter | None = None


def _exporter() -> _Exporter:
    """Return the process exporter, starting it on the first record."""
    global _EXPORTER
    with _EXPORT_LOCK:
        if _EXPORTER is None:
            _EXPORTER = _Exporter()
        return _EXPORTER


def _emit(record: dict[str, Any]) -> None:
    """Hand one finished record to the export thread; a failure never reaches the caller."""
    try:
        line = json.dumps(record, separators=(",", ":"), default=str)
    except (TypeError, ValueError):  # pragma: no cover - facts are bounded already
        logger.warning("operation profiling could not serialize a measurement")
        return
    sink = (os.environ.get(ENV_PROFILING_SINK) or "").strip() or None
    try:
        _exporter().offer(line, sink)
    except Exception as exc:  # pragma: no cover - guarded in _Exporter too
        logger.warning("operation profiling could not publish a measurement (%s)", exc)
