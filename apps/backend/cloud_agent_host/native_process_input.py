"""One resident process's stdin: whole protocol lines, fenced to one activation."""

from __future__ import annotations

import contextlib
import threading
from typing import TYPE_CHECKING

from cloud_agent_host.driver_errors import (
    DriverError,
    QuestionWriteRefused,
    StaleActivationWrite,
)

if TYPE_CHECKING:
    from collections.abc import Callable


class NativeProcessInput:
    """Serialize native protocol lines and fence them to one activation.

    A successor activation takes ownership under the write lock before its first prompt, so
    an older answer queued behind it is refused. A current writer that waits past the lock
    timeout retires the process, trading a possible cold restart during slow I/O for a
    bounded handoff. So does an activation that ends during its admitted write, since a
    partial frame may still reach stdin.
    """

    def __init__(
        self,
        write_line: Callable[[str], None],
        retire: Callable[[], None],
        *,
        lock_timeout_s: float = 5.0,
    ) -> None:
        self._write_line = write_line
        self._retire_process = retire
        self._lock_timeout_s = lock_timeout_s
        self._write_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._activation: object | None = None
        self._last_activation: object | None = None
        self._writing_activation: object | None = None
        self._retired = False
        self._kill_started = False

    @property
    def retired(self) -> bool:
        """Whether an ambiguous or failed write made this process unusable."""
        with self._state_lock:
            return self._retired

    def _owns_locked(self, activation: object | None, *, allow_ended: bool) -> bool:
        return (
            activation is None
            or self._activation is activation
            or (allow_ended and self._activation is None and self._last_activation is activation)
        )

    def _validate_locked(self, activation: object | None, *, allow_ended: bool) -> None:
        if self._retired:
            raise DriverError("resident process input is retired")
        if not self._owns_locked(activation, allow_ended=allow_ended):
            raise StaleActivationWrite("resident activation no longer owns process input")

    def write(
        self,
        line: str,
        *,
        activation: object | None = None,
        activate: bool = False,
        end_activation: bool = False,
        allow_ended_activation: bool = False,
        admission: Callable[[], bool] | None = None,
    ) -> None:
        """Write one complete line, admitting it only for its activation."""
        if activate and activation is None:
            raise ValueError("an activation is required to admit a resident turn")
        if not self._write_lock.acquire(timeout=self._lock_timeout_s):
            with self._state_lock:
                stale = not activate and not self._owns_locked(
                    activation, allow_ended=allow_ended_activation
                )
                retire_process = False if stale else self._mark_retired_locked()
            if stale:
                raise StaleActivationWrite("resident activation no longer owns process input")
            self._run_retirement(retire_process)
            raise DriverError("resident process input stayed blocked; process was retired")
        try:
            with self._state_lock:
                if activate and not self._retired:
                    self._activation = self._last_activation = activation
                self._validate_locked(activation, allow_ended=allow_ended_activation)
            # ``admission`` takes its short-lived ownership lock here, once this write is
            # next; it must never wait for the write lock while holding that lock.
            if admission is not None and not admission():
                raise QuestionWriteRefused("native question was withdrawn before delivery")
            with self._state_lock:
                self._validate_locked(activation, allow_ended=allow_ended_activation)
                self._writing_activation = activation
            try:
                self._write_line(line)
            except Exception:
                self._retire()
                raise
            finally:
                with self._state_lock:
                    if self._writing_activation is activation:
                        self._writing_activation = None
                if end_activation and activation is not None:
                    self.end_activation(activation)
        finally:
            self._write_lock.release()

    def end_activation(self, activation: object) -> None:
        """Fence queued writes from an activation that has ended."""
        with self._state_lock:
            if self._activation is activation:
                self._activation = None
            retire_process = self._writing_activation is activation
            if retire_process:
                # The admitted write may still be buffered in the pipe.
                retire_process = self._mark_retired_locked()
        self._run_retirement(retire_process)

    def close_input(self, close_stdin: Callable[[], None]) -> None:
        """Close stdin only after writers drain, retiring a stuck process."""
        if not self._write_lock.acquire(timeout=self._lock_timeout_s):
            self._retire()
            return
        try:
            with self._state_lock:
                self._retired = True
                self._activation = None
            try:
                close_stdin()
            except Exception:
                self._retire()
                raise
        finally:
            self._write_lock.release()

    def _retire(self) -> None:
        with self._state_lock:
            retire_process = self._mark_retired_locked()
        self._run_retirement(retire_process)

    def _mark_retired_locked(self) -> bool:
        """Mark the writer unusable; whether this caller must kill the process."""
        self._retired = True
        if self._kill_started:
            return False
        self._kill_started = True
        return True

    def _run_retirement(self, should_retire: bool) -> None:
        if not should_retire:
            return
        with contextlib.suppress(Exception):
            self._retire_process()
