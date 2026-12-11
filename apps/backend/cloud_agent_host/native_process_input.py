"""One resident process's stdin: whole protocol lines, fenced to one activation.

Every session that keeps a native process between turns writes its prompts,
question answers, injected input and protocol controls through one
:class:`NativeProcessInput`, so lines never interleave and a write queued by an
activation that has ended never reaches its successor.
"""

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

    The lock belongs to one resident process. A successor activation changes
    ownership while holding that lock before writing its first prompt, so an
    old answer queued behind it is refused without retiring the successor. A
    non-stale writer that waits past the bounded lock timeout retires the
    process, even when that waiter has not written yet: sustained serialization
    delay can leave an admitted frame or cancellation unable to make progress.
    This trades a possible cold restart during slow-but-progressing I/O for
    bounded handoff and ownership correctness. An ended activation's admitted
    write also retires the process because a partial frame may still reach
    stdin after ownership ends.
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

    def _validate_activation_locked(
        self,
        activation: object | None,
        *,
        activate: bool,
        allow_ended_activation: bool,
    ) -> None:
        """Validate or claim activation ownership while the state lock is held."""
        if activate:
            self._activation = activation
            self._last_activation = activation
        elif (
            activation is not None
            and self._activation is not activation
            and not (
                allow_ended_activation
                and self._activation is None
                and self._last_activation is activation
            )
        ):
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
                stale = (
                    not activate
                    and activation is not None
                    and self._activation is not activation
                    and not (
                        allow_ended_activation
                        and self._activation is None
                        and self._last_activation is activation
                    )
                )
                retire_process = False if stale else self._mark_retired_locked()
            if stale:
                raise StaleActivationWrite("resident activation no longer owns process input")
            self._run_retirement(retire_process)
            raise DriverError("resident process input stayed blocked; process was retired")
        try:
            with self._state_lock:
                if self._retired:
                    raise DriverError("resident process input is retired")
                self._validate_activation_locked(
                    activation,
                    activate=activate,
                    allow_ended_activation=allow_ended_activation,
                )
            # The process writer lock is the transport-admission boundary. A
            # question callback may take its short-lived ownership lock here,
            # after serialization is acquired and before any bytes are sent.
            # It must never wait for this writer lock while holding that lock.
            if admission is not None and not admission():
                raise QuestionWriteRefused("native question was withdrawn before delivery")
            with self._state_lock:
                if self._retired:
                    raise DriverError("resident process input is retired")
                self._validate_activation_locked(
                    activation,
                    activate=False,
                    allow_ended_activation=allow_ended_activation,
                )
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
                # An admitted write may still be buffered in the pipe after
                # ownership ends, so poison it before a successor can claim it.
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
        """Poison first, then kill once so no later activation can reuse input."""
        with self._state_lock:
            retire_process = self._mark_retired_locked()
        self._run_retirement(retire_process)

    def _mark_retired_locked(self) -> bool:
        """Mark the writer unusable and return whether this caller must kill it."""
        self._retired = True
        if self._kill_started:
            return False
        self._kill_started = True
        return True

    def _run_retirement(self, should_retire: bool) -> None:
        """Retire the native process outside the writer state lock."""
        if not should_retire:
            return
        with contextlib.suppress(Exception):
            self._retire_process()
