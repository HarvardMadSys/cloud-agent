"""The thread that keeps on disk what a running sandbox's checkpoint has to cover.

A sandbox manager that is killed takes with it which chats a sandbox holds, how far each got and
which start began the run. The next one stops the sandbox, and can take a checkpoint that lets it
move to another host only if it can say these. So each change is recorded within a second or so.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from cloud_agent_host.archive.sandbox_checkpoint_store import checkpoint_members
from cloud_agent_shared.log_context import bind

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.container.chat_sandbox import ChatSandboxInspection, ChatSandboxSpec
    from cloud_agent_host.loops import HostLoops
    from cloud_agent_host.member_manifest import SharedMemberManifest
    from cloud_agent_host.supervisor.shared_session_state import SharedSessionState, _Group

logger = logging.getLogger(__name__)

#: How often the thread looks for runs that changed.
RUN_RECORD_POLL_S: Final = 1.0
#: The longest wait after a record that could not be written, as on a full disk. Each doubles.
MAX_RETRY_WAIT_S: Final = 60.0


@dataclass(frozen=True)
class _Run:
    """One running group, as the lock showed it."""

    spec: ChatSandboxSpec
    inspection: ChatSandboxInspection
    members: tuple[SharedMemberManifest, ...]
    start_seq: int | None

    def said(self) -> tuple[Any, ...]:
        """All that its record says, without what else changes during a turn."""
        container = (self.inspection.container_id, self.inspection.started_at)
        return self.spec.generation, container, self.start_seq, checkpoint_members(self.members)


class RunRecorder:
    """Record each running group's members and start fence whenever one of them changes."""

    def __init__(
        self,
        state: SharedSessionState,
        *,
        loops: HostLoops,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._state = state
        self._loops = loops
        self._archive = state.archive
        #: What was recorded last of each sandbox.
        self._recorded: dict[str, tuple[Any, ...]] = {}
        #: How often a sandbox could not be recorded since it last was, and when to try again.
        self._failures: dict[str, tuple[int, float]] = {}
        self._clock = clock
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
        """Record every running group whose record would now say something else."""
        with self._state.lock:
            runs = {
                sandbox_id: _Run(
                    spec=group.spec,
                    inspection=group.inspection,
                    members=self._state.archive_members_locked(group),
                    start_seq=group.life.run.checkpoint_seq,
                )
                for sandbox_id, group in self._state.groups.items()
                if _runs_on_locked(group)
            }
        for sandbox_id, run in runs.items():
            with bind(sandbox_id=sandbox_id):
                self._record(sandbox_id, run)
        for kept in (self._recorded, self._failures):
            for sandbox_id in kept.keys() - runs.keys():
                del kept[sandbox_id]

    @property
    def records_nothing(self) -> bool:
        """Whether sandboxes run and none stands as recorded: then the whole host fails, not one."""
        return bool(self._failures) and not self._recorded

    def _record(self, sandbox_id: str, run: _Run) -> None:
        """Record one run unless its record says the same, or could not be written just now."""
        said = run.said()
        failures, retry_at = self._failures.get(sandbox_id, (0, 0.0))
        if self._recorded.get(sandbox_id) == said or self._clock() < retry_at:
            return
        written = self._archive.record_run(
            run.spec, run.inspection, run.members, start_seq=run.start_seq
        )
        if written:
            self._recorded[sandbox_id] = said
            if self._failures.pop(sandbox_id, None):
                _log(logging.INFO, "sandbox_run_recorded_again", sandbox_id, "is recorded again")
            return
        self._recorded.pop(sandbox_id, None)
        if written is None:
            # Nothing is kept while checkpoints are off. The next pass asks again.
            self._failures.pop(sandbox_id, None)
            return
        wait_s = min(RUN_RECORD_POLL_S * 2 ** min(failures + 1, 16), MAX_RETRY_WAIT_S)
        self._failures[sandbox_id] = (failures + 1, self._clock() + wait_s)
        if not failures:
            _log(
                logging.WARNING,
                "sandbox_run_unrecorded",
                sandbox_id,
                "could not be recorded; it is tried again without another warning",
            )

    def _run(self) -> None:
        while not self._closed.wait(RUN_RECORD_POLL_S):
            with self._loops.run("run_recorder") as this_pass:
                self.record_changed()
                if self.records_nothing:
                    this_pass.failed("runs_unrecorded")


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


def _log(level: int, event: str, sandbox_id: str, said: str) -> None:
    logger.log(
        level,
        "running sandbox %s",
        said,
        extra={"event": event, "sandbox_id": sandbox_id},
    )
