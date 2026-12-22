"""Stopping settled idle sandboxes without holding up the host heartbeat."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any

from cloud_agent_host.logging_utils import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable

# Log records keep the name they had while all of this was runner.py.
logger = get_logger("cloud_agent_host.runner")


_RETAINED_STOP_COMMAND_MAX = 128


_RetainedStopKey = tuple[str, int, int]


class RetainedSandboxStopWorker:
    """Keep synchronous sandbox manager stops off the host-heartbeat thread.

    The control plane repeats a durable stop fence until Docker reports the
    group stopped. Exact duplicate fences are ignored and overflow is left for
    a later heartbeat. Closing discards pending work but joins the one request
    already in flight, including a bounded synchronous final archive.
    """

    def __init__(
        self,
        apply: Callable[[list[dict[str, Any]]], None],
        *,
        max_commands: int = _RETAINED_STOP_COMMAND_MAX,
    ) -> None:
        if max_commands < 1:
            raise ValueError("retained stop worker capacity must be positive")
        self._apply = apply
        self._max_commands = max_commands
        self._condition = threading.Condition()
        self._pending: dict[_RetainedStopKey, dict[str, Any]] = {}
        self._active: set[_RetainedStopKey] = set()
        self._closed = False
        self._thread: threading.Thread | None = None

    @staticmethod
    def _key(command: dict[str, Any]) -> _RetainedStopKey | None:
        thread_id = command.get("thread_id")
        generation = command.get("generation")
        activation = command.get("activation_generation")
        if (
            not isinstance(thread_id, str)
            or not thread_id
            or isinstance(generation, bool)
            or not isinstance(generation, int)
            or generation < 1
            or isinstance(activation, bool)
            or not isinstance(activation, int)
            or activation < 0
        ):
            return None
        return thread_id, generation, activation

    def submit(self, commands: list[dict[str, Any]]) -> None:
        """Admit unique exact fences without ever waiting for sandbox manager I/O."""
        invalid = 0
        overflow = 0
        with self._condition:
            if self._closed:
                return
            for command in commands:
                key = self._key(command)
                if key is None:
                    invalid += 1
                    continue
                if key in self._pending or key in self._active:
                    continue
                if len(self._pending) + len(self._active) >= self._max_commands:
                    overflow += 1
                    continue
                self._pending[key] = dict(command)
            if self._pending and self._thread is None:
                self._thread = threading.Thread(
                    target=self._run,
                    daemon=True,
                    name="agent-retained-sandbox-stop",
                )
                self._thread.start()
            self._condition.notify_all()
        if invalid:
            logger.warning(
                "agent_retained_stop_command_invalid",
                extra={"event": "agent_retained_stop_command_invalid", "count": invalid},
            )
        if overflow:
            logger.warning(
                "agent_retained_stop_queue_full",
                extra={
                    "event": "agent_retained_stop_queue_full",
                    "count": overflow,
                    "capacity": self._max_commands,
                },
            )

    def close(self) -> None:
        """Seal intake, abandon pending durable commands, and join active I/O."""
        with self._condition:
            self._closed = True
            dropped = len(self._pending)
            self._pending.clear()
            self._condition.notify_all()
            thread = self._thread
        if dropped:
            logger.info(
                "agent_retained_stop_shutdown_drop",
                extra={"event": "agent_retained_stop_shutdown_drop", "count": dropped},
            )
        if thread is not None and thread is not threading.current_thread():
            thread.join()

    def _run(self) -> None:
        while True:
            with self._condition:
                while not self._pending:
                    if self._closed:
                        return
                    self._condition.wait()
                key = next(iter(self._pending))
                command = self._pending.pop(key)
                self._active.add(key)
            try:
                self._apply([command])
            except Exception:
                logger.exception(
                    "agent_retained_stop_worker_failed",
                    extra={"event": "agent_retained_stop_worker_failed"},
                )
            finally:
                with self._condition:
                    self._active.discard(key)
                    self._condition.notify_all()
