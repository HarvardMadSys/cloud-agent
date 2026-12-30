"""The checkpoint each stop owes: on record before the stop, taken by the stop or by a retry."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cloud_agent_host.archive.checkpoint_retries import (
    MAX_CHECKPOINT_RECOVERIES,
    MAX_FAILED_BEGINNINGS,
    CheckpointRetries,
    checkpoint_fault_passes,
)
from cloud_agent_host.archive.sandbox_archives import ArchiveNoSpace, safe_archive_error_type
from cloud_agent_host.container.chat_sandbox_models import ArchiveExportTooLarge

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.archive.sandbox_checkpoint_store import (
        OwedCheckpoint,
        SandboxCheckpointStore,
    )
    from cloud_agent_host.container.chat_sandbox import ChatSandboxInspection, ChatSandboxSpec
    from cloud_agent_host.member_manifest import SharedMemberManifest
    from cloud_agent_shared.sandbox_incidents import UnarchivedKind
    from cloud_agent_shared.sandbox_restore import SandboxCheckpointMember

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CheckpointedRun:
    """What a stop's checkpoint has to say of the run the stop ended."""

    members: tuple[SharedMemberManifest | SandboxCheckpointMember, ...]
    start_seq: int | None


class OwedCheckpoints:
    """Keep what each stopped container owes until it is stored, given up or started over."""

    def __init__(
        self,
        store: SandboxCheckpointStore,
        *,
        on_given_up: Callable[[UnarchivedKind, str, str, int | None], None],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """``on_given_up`` hears of every checkpoint that no try will store any more.

        It gets the reason, the sandbox id, the container id, and the bytes that were allowed or
        that the disk had room for, if one of these was the reason.
        """
        self._store = store
        self._on_given_up = on_given_up
        self._retries = CheckpointRetries(clock=clock)
        self._leaves = False

    def leave(self) -> None:
        """Begin no more of those on record: this manager ends, and the next one takes them."""
        self._leaves = True

    def due(self) -> list[str]:
        """The sandboxes whose checkpoint a retry is to begin now, none once this manager ends."""
        return [] if self._leaves else self._retries.due()

    def of(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> OwedCheckpoint | None:
        """What this exact container owes for its last run."""
        return self._store.owed(spec, inspection)

    def unreadable(self, sandbox_id: str) -> bool:
        """Whether there is a record for a sandbox that does not say what it owes."""
        return self._store.owed_unreadable(sandbox_id)

    def waits(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> bool:
        """Whether a retry is to take this container's checkpoint, or to say that none can."""
        return self.of(spec, inspection) is not None or self.unreadable(spec.sandbox_id)

    def running(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        members: tuple[SharedMemberManifest, ...],
        start_seq: int | None,
    ) -> bool:
        """Record what a container that runs will owe; ``False`` when it could not be written.

        A run without a start fence owes nothing that could be used.
        """
        if start_seq is None:
            self._store.owes_nothing(spec, inspection)
            return True
        return self._store.owe(spec, inspection, members, start_seq=start_seq, before_its_stop=True)

    def stopping(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        members: tuple[SharedMemberManifest, ...],
        start_seq: int | None,
    ) -> CheckpointedRun:
        """Record the checkpoint of this stop, in case it was not recorded before the stop.

        Without a start fence this may be the retry of a manager that took over, and the record of
        the one before it says which run this was.
        """
        if start_seq is None:
            owed = self.of(spec, inspection)
            if owed is not None:
                return CheckpointedRun(owed.members, owed.start_seq)
        else:
            self._store.owe(spec, inspection, members, start_seq=start_seq)
        return CheckpointedRun(members, start_seq)

    def leave_to_retry(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        run: CheckpointedRun | None = None,
        *,
        wanted: bool = True,
    ) -> bool:
        """Leave what a stopped container owes to a retry, or to the next manager if this one ends.

        A retry holds nobody up. One that already waits after a fault keeps its time. ``False``
        without a record of ``run``, or when a retry is not ``wanted`` and this manager goes on:
        the stop then takes the checkpoint itself.
        """
        if not (wanted or self._leaves):
            return False
        # Read back: a record that could not be written leaves nothing to take it by.
        owed = self.of(spec, inspection)
        if run is None:
            if not self.waits(spec, inspection):
                return False
        elif owed is None or owed.start_seq != run.start_seq:
            return False
        if self._leaves:
            _log(logging.INFO, "sandbox_checkpoint_left", spec, "left to the next sandbox manager")
        else:
            self._retries.at_once(spec.sandbox_id, inspection.container_id)
        return True

    def begin(
        self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection, owed: OwedCheckpoint
    ) -> OwedCheckpoint | None:
        """Count one more try of ``owed`` before it runs, and return the new record.

        ``None`` when the record could not be written; the debt then waits. A try that is not on
        record could end one manager after another without an end.
        """
        begun = owed.model_copy(update={"recoveries": owed.recoveries + 1})
        if not self._store.owe(
            spec,
            inspection,
            begun.members,
            start_seq=begun.start_seq,
            recoveries=begun.recoveries,
        ):
            self.not_begun(spec, inspection.container_id, "NotRecorded")
            return None
        self._retries.begun(spec.sandbox_id)
        _log(logging.INFO, "sandbox_checkpoint_resumed", spec, "of an earlier stop is taken")
        return begun

    def put_back(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        begun: OwedCheckpoint,
        owed: OwedCheckpoint,
        *,
        stopped_midway: bool,
    ) -> None:
        """Take back a try that gave way. It is due again later, unless the container starts.

        One that was ``stopped_midway`` had work done for nothing, so each of these makes the next
        wait longer.
        """
        self._store.not_begun(begun, owed)
        later = self._retries.gave_way if stopped_midway else self._retries.later
        retry_in_s = later(spec.sandbox_id, inspection.container_id)
        _log(
            logging.INFO,
            "sandbox_checkpoint_abandoned",
            spec,
            "is not taken now: its sandbox or the host's capture slot is needed",
            retry_in_s=retry_in_s,
        )

    def not_begun(self, spec: ChatSandboxSpec, container_id: str, error_type: str) -> None:
        """Try a checkpoint again later that could not even be begun, or give it up at last.

        Its record does not count these: a fault of the host's, as while Docker restarts, is none
        of the checkpoint's.
        """
        failures = self._retries.not_begun(spec.sandbox_id)
        if failures >= MAX_FAILED_BEGINNINGS:
            self.give_up(spec, container_id, error_type)
        else:
            self._retries.later(spec.sandbox_id, container_id, recoveries=failures - 1)

    def failed(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        run: CheckpointedRun,
        error: Exception,
        max_bytes: int,
        begun: OwedCheckpoint | None = None,
    ) -> None:
        """Try a checkpoint again later that ``error`` kept from being stored, or give it up.

        It is given up when the fault will not pass, when it was begun as often as a debt allows,
        and without a record of it. ``max_bytes`` is what it was allowed to take.
        """
        owed = self.of(spec, inspection) if checkpoint_fault_passes(error) else None
        if (
            owed is None
            or owed.start_seq != run.start_seq
            or owed.recoveries >= MAX_CHECKPOINT_RECOVERIES
        ):
            kind: UnarchivedKind = "checkpoint_failed"
            limit = None
            if isinstance(error, ArchiveExportTooLarge):
                kind, limit = "checkpoint_too_large", max_bytes
            elif isinstance(error, ArchiveNoSpace):
                kind, limit = "checkpoint_no_space", error.room_bytes
            self.give_up(
                spec,
                inspection.container_id,
                safe_archive_error_type(error),
                begun,
                kind=kind,
                limit=limit,
            )
            return
        retry_in_s = self._retries.later(
            spec.sandbox_id, inspection.container_id, recoveries=owed.recoveries
        )
        _log(
            logging.WARNING,
            "sandbox_checkpoint_delayed",
            spec,
            "not stored; it is tried again",
            error_type=safe_archive_error_type(error),
            retry_in_s=retry_in_s,
        )

    def give_up(
        self,
        spec: ChatSandboxSpec,
        container_id: str,
        error_type: str,
        begun: OwedCheckpoint | None = None,
        *,
        kind: UnarchivedKind = "checkpoint_failed",
        limit: int | None = None,
    ) -> None:
        """Say that a stop's checkpoint is not stored and will not be, and forget it."""
        _log(
            logging.WARNING,
            "sandbox_checkpoint_failed",
            spec,
            "failed; the clean stop still completes",
            error_type=error_type,
        )
        self._on_given_up(kind, spec.sandbox_id, container_id, limit)
        self.settle(spec.sandbox_id, begun)

    def settle(self, sandbox_id: str, begun: OwedCheckpoint | None = None) -> None:
        """Forget the checkpoint a sandbox owes, and when it was to be tried again.

        A retry names the record it ``begun``: a debt of a later stop is not its to settle.
        """
        if begun is None:
            self._store.settle(sandbox_id)
        elif not self._store.settle_begun(begun):
            return
        self._retries.forget(sandbox_id)

    def unusable(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> None:
        """Forget the checkpoint of a run that ends with a chat's own history not flushed.

        Nothing recorded of this run while it went on may bring the debt back.
        """
        self._store.stops_owing_nothing(spec, inspection)
        self._retries.forget(spec.sandbox_id)

    def forget_due(self, sandbox_id: str) -> None:
        """Try no more what a sandbox no longer owes."""
        self._retries.forget(sandbox_id)


def _log(level: int, event: str, spec: ChatSandboxSpec, said: str, **details: object) -> None:
    logger.log(
        level,
        "sandbox checkpoint %s",
        said,
        extra={
            "event": event,
            "sandbox_id": spec.sandbox_id,
            "generation": spec.generation,
            **details,
        },
    )
