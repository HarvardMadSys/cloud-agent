"""The thread that takes the checkpoints which stops still owe, giving way to whoever comes.

One runs at a time, as every capture takes the host's one slot. Until its turn comes a sandbox is
not touched or marked in any way. While it runs, its group only names the retry
(``GroupLifecycleState.checkpoint_retry``), which refuses no operation: a start abandons it and
goes on, and only a deletion waits for it to end.
"""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING, Final

from cloud_agent_host.archive.archive_failure_diagnostics import _safe_error_type
from cloud_agent_host.archive.running_retry import RunningRetry
from cloud_agent_host.supervisor.group_lifecycle import Operation

if TYPE_CHECKING:
    from cloud_agent_host.supervisor.shared_session_state import SharedSessionState, _Group

logger = logging.getLogger(__name__)

#: How often the thread looks whether a checkpoint is due.
CHECKPOINT_RETRY_POLL_S: Final = 1.0


class CheckpointRetryWorker:
    """Take each owed checkpoint once it is due and nobody is using its sandbox."""

    def __init__(self, state: SharedSessionState) -> None:
        self._state = state
        self._manager = state.manager
        self._archive = state.archive
        self._thread: threading.Thread | None = None
        self._closed = threading.Event()

    def start(self) -> None:
        """Begin the thread again, once an earlier one has ended."""
        self.quiesce()
        self._closed.clear()
        self._thread = threading.Thread(
            target=self._run, daemon=True, name="shared-sandbox-checkpoint-retry"
        )
        self._thread.start()

    def abandon(self) -> None:
        """Begin no more retries, and tell the one that runs to stop. Returns at once."""
        self._closed.set()
        with self._state.lock:
            for group in self._state.groups.values():
                group.life.abandon_checkpoint_retry_locked()

    def quiesce(self) -> None:
        """As :meth:`abandon`, and wait until the thread has ended.

        What it did not store stays on record for the next start.
        """
        self.abandon()
        if self._thread is not None:
            self._thread.join()
            self._thread = None

    def run_due(self) -> None:
        """Take each checkpoint that is due, one after the other."""
        for sandbox_id in self._archive.checkpoints_due():
            with self._state.lock:
                if self._closed.is_set():
                    return
                group = self._state.groups.get(sandbox_id)
                # It goes on being due while its sandbox is in use.
                if (
                    group is None
                    or group.inspection.running
                    or group.life.checkpoint_retry is not None
                    or group.lifecycle.refusal(Operation.ARCHIVE) is not None
                ):
                    continue
                retry = RunningRetry()
                group.life.begin_checkpoint_retry_locked(retry)
            try:
                self._take(group, retry)
            finally:
                with self._state.lock:
                    group.life.end_checkpoint_retry_locked(retry)

    def _take(self, group: _Group, retry: RunningRetry) -> None:
        """Take one group's checkpoint; one that could not be begun waits."""
        spec, known = group.spec, group.inspection
        try:
            # The record is of one run of one container, so both are read again.
            current = self._manager.inspect(spec.container_name)
            if current is not None and current.container_id == known.container_id:
                self._archive.retry_checkpoint(spec, current, retry)
                return
        except Exception as exc:
            logger.warning(
                "owed sandbox checkpoint could not be begun; it is tried again",
                extra={
                    "event": "sandbox_checkpoint_retry_not_begun",
                    "sandbox_id": spec.sandbox_id,
                    "generation": spec.generation,
                    "error_type": _safe_error_type(exc),
                },
            )
        self._archive.delay_checkpoint(spec.sandbox_id, known.container_id)

    def _run(self) -> None:
        while not self._closed.wait(CHECKPOINT_RETRY_POLL_S):
            try:
                self.run_due()
            except Exception as exc:
                logger.warning(
                    "sandbox checkpoint retries failed",
                    extra={
                        "event": "sandbox_checkpoint_retries_failed",
                        "error_type": _safe_error_type(exc),
                    },
                )
