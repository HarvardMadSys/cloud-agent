"""Stopping settled idle sandboxes without holding up the host heartbeat."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any

from cloud_agent_host.logging_utils import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable

logger = get_logger("cloud_agent_host.runner")

_RETAINED_STOP_COMMAND_MAX = 128
#: Stops at once. One can take a minute, for its turn to be archived or a container that gives no
#: answer. Below the sandbox manager's own places for stops, which it needs for others too.
_RETAINED_STOPS_AT_ONCE = 4

_RetainedStopKey = tuple[str, int, int]


class RetainedSandboxStopWorker:
    """Keep synchronous sandbox manager stops off the host-heartbeat thread.

    The control plane repeats a durable stop fence until Docker reports the
    group stopped, so duplicates are ignored and overflow waits for a later
    heartbeat. A few sandboxes stop at once, each by one request at a time.
    Closing joins the requests already in flight.
    """

    def __init__(self, apply: Callable[[list[dict[str, Any]]], None]) -> None:
        self._apply = apply
        self._condition = threading.Condition()
        self._pending: dict[_RetainedStopKey, dict[str, Any]] = {}
        self._active: set[_RetainedStopKey] = set()
        self._closed = False
        self._threads: list[threading.Thread] = []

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
                if len(self._pending) + len(self._active) >= _RETAINED_STOP_COMMAND_MAX:
                    overflow += 1
                    continue
                self._pending[key] = dict(command)
            wanted = min(len(self._pending) + len(self._active), _RETAINED_STOPS_AT_ONCE)
            while len(self._threads) < wanted:
                thread = threading.Thread(
                    target=self._run,
                    daemon=True,
                    name="agent-retained-sandbox-stop",
                )
                thread.start()
                self._threads.append(thread)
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
                    "capacity": _RETAINED_STOP_COMMAND_MAX,
                },
            )

    def close(self) -> None:
        """Seal intake, abandon pending durable commands, and join active I/O."""
        with self._condition:
            self._closed = True
            dropped = len(self._pending)
            self._pending.clear()
            self._condition.notify_all()
            threads = tuple(self._threads)
        if dropped:
            logger.info(
                "agent_retained_stop_shutdown_drop",
                extra={"event": "agent_retained_stop_shutdown_drop", "count": dropped},
            )
        for thread in threads:
            if thread is not threading.current_thread():
                thread.join()

    def _next_locked(self) -> _RetainedStopKey | None:
        """The oldest command for a sandbox that no request stops now."""
        stopping = {thread_id for thread_id, _generation, _activation in self._active}
        return next((key for key in self._pending if key[0] not in stopping), None)

    def _run(self) -> None:
        while True:
            with self._condition:
                while (key := self._next_locked()) is None:
                    if self._closed:
                        return
                    self._condition.wait()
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
