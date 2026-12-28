"""The thread that keeps on disk what a running sandbox's checkpoint has to cover.

A sandbox manager that is killed takes with it which chats a sandbox holds, how far each got and
which start began the run. The next one stops the sandbox, and can take a checkpoint that lets it
move to another host only if it can say these. So each change is recorded within a second or so.
"""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING, Any, Final

from cloud_agent_host.archive.archive_failure_diagnostics import _safe_error_type

if TYPE_CHECKING:
    from cloud_agent_host.supervisor.shared_session_state import SharedSessionState, _Group

logger = logging.getLogger(__name__)

#: How often the thread looks for runs that changed.
RUN_RECORD_POLL_S: Final = 1.0


class RunRecorder:
    """Record each running group's members and start fence whenever one of them changes."""

    def __init__(self, state: SharedSessionState) -> None:
        self._state = state
        self._archive = state.archive
        #: What was recorded last of each sandbox.
        self._recorded: dict[str, tuple[Any, ...]] = {}
        self._thread: threading.Thread | None = None
        self._closed = threading.Event()

    def start(self) -> None:
        """Begin the thread again, once an earlier one has ended."""
        self.quiesce()
        self._closed.clear()
        self._thread = threading.Thread(
            target=self._run, daemon=True, name="shared-sandbox-run-recorder"
        )
        self._thread.start()

    def quiesce(self) -> None:
        """End the thread and wait for it."""
        self._closed.set()
        if self._thread is not None:
            self._thread.join()
            self._thread = None

    def record_changed(self) -> None:
        """Record every running group that changed since it was recorded last."""
        with self._state.lock:
            runs = {
                sandbox_id: self._run_locked(group)
                for sandbox_id, group in self._state.groups.items()
                if _runs_on_locked(group)
            }
        for sandbox_id, run in runs.items():
            if self._recorded.get(sandbox_id) != run:
                spec, inspection, members, start_seq = run
                if self._archive.record_run(spec, inspection, members, start_seq=start_seq):
                    self._recorded[sandbox_id] = run
        for sandbox_id in self._recorded.keys() - runs.keys():
            del self._recorded[sandbox_id]

    def _run_locked(self, group: _Group) -> tuple[Any, ...]:
        return (
            group.spec,
            group.inspection,
            self._state.archive_members_locked(group),
            group.life.run.checkpoint_seq,
        )

    def _run(self) -> None:
        while not self._closed.wait(RUN_RECORD_POLL_S):
            try:
                self.record_changed()
            except Exception as exc:
                logger.warning(
                    "running sandboxes could not be recorded",
                    extra={"event": "sandbox_runs_unrecorded", "error_type": _safe_error_type(exc)},
                )


def _runs_on_locked(group: _Group) -> bool:
    """Whether the group is in a run of this manager's: one it found is stopped, not recorded."""
    life = group.life
    return (
        group.inspection.running
        and life.start is None
        and life.stop is None
        and life.orphan is None
        and not life.container_lost
        and not life.final_archive_pending
        and not life.final_archive_blocked
    )
