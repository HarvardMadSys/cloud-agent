"""The thread that takes the checkpoints which stops still owe, giving way to whoever comes.

One runs at a time, as every capture takes the host's one slot. It has that slot only while no
stop wants it: none begins while the stop worker has a stop or lets one have its turn, and one that
runs gives way when such work, or any other capture, comes. Until its turn comes a sandbox is not
touched or marked in any way. While it runs, its group only names the retry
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
from cloud_agent_shared.errors import SandboxError
from cloud_agent_shared.log_context import bind

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.loops import HostLoops, LoopPass
    from cloud_agent_host.supervisor.shared_session_state import SharedSessionState, _Group

logger = logging.getLogger(__name__)

#: How often the thread looks whether a checkpoint is due.
CHECKPOINT_RETRY_POLL_S: Final = 1.0


class CheckpointRetryWorker:
    """Take each owed checkpoint once it is due and nobody is using its sandbox."""

    def __init__(
        self, state: SharedSessionState, *, busy: Callable[[], bool], loops: HostLoops
    ) -> None:
        self._state = state
        self._busy = busy
        self._loops = loops
        self._running: RunningRetry | None = None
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

    def give_way(self) -> None:
        """Tell the retry that runs to stop, as a stop needs the host's capture slot."""
        retry = self._running
        if retry is not None:
            retry.abandon()

    def quiesce(self) -> None:
        """As :meth:`abandon`, and wait until the thread has ended.

        What it did not store stays on record for the next start.
        """
        self.abandon()
        if self._thread is not None:
            self._thread.join()
            self._thread = None

    def run_due(self, this_pass: LoopPass | None = None) -> None:
        """Take each checkpoint that is due, one after the other.

        One can take 12 minutes, so each it is done with counts as a success of ``this_pass``.
        """
        for sandbox_id in self._archive.checkpoints_due():
            # Known before the question, so that a stop which comes after it ends this retry.
            self._running = retry = RunningRetry()
            try:
                if self._busy() or self._closed.is_set():
                    return
                with bind(sandbox_id=sandbox_id):
                    done = self._retry(sandbox_id, retry)
                if done and this_pass is not None:
                    this_pass.succeeded()
            finally:
                self._running = None

    def _retry(self, sandbox_id: str, retry: RunningRetry) -> bool:
        """Try one checkpoint, or answer ``False``: it stays due while its sandbox is in use."""
        with self._state.lock:
            group = self._state.groups.get(sandbox_id)
            if (
                self._closed.is_set()
                or group is None
                or group.inspection.running
                or group.life.checkpoint_retry is not None
                or group.lifecycle.refusal(Operation.ARCHIVE) is not None
            ):
                return False
            group.life.begin_checkpoint_retry_locked(retry)
        try:
            self._take(group, retry)
        finally:
            with self._state.lock:
                group.life.end_checkpoint_retry_locked(retry)
        return True

    def _take(self, group: _Group, retry: RunningRetry) -> None:
        """Take one group's checkpoint; one that could not be begun waits."""
        spec, known = group.spec, group.inspection
        try:
            # The record is of one run of one container, so both are read again.
            current = self._manager.inspect(spec.container_name)
            if current is None or current.container_id != known.container_id:
                raise SandboxError("the stopped container is not there")
            self._archive.retry_checkpoint(spec, current, retry)
        except Exception as exc:
            error_type = _safe_error_type(exc)
            logger.warning(
                "owed sandbox checkpoint could not be begun; it is tried again",
                extra={
                    "event": "sandbox_checkpoint_retry_not_begun",
                    "sandbox_id": spec.sandbox_id,
                    "generation": spec.generation,
                    "error_type": error_type,
                },
            )
            self._archive.checkpoint_not_begun(spec, known.container_id, error_type)

    def _run(self) -> None:
        while not self._closed.wait(CHECKPOINT_RETRY_POLL_S):
            with self._loops.run("checkpoint_retry") as this_pass:
                self.run_due(this_pass)
