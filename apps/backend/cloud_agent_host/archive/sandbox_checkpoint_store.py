"""Checkpoint errors and durable host-local receipt storage."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import threading
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field

from cloud_agent_host.atomic_file import atomic_replace_bytes
from cloud_agent_host.container.chat_sandbox_models import ArchiveExportTooLarge
from cloud_agent_shared.errors import SandboxError
from cloud_agent_shared.sandbox_restore import SandboxCheckpointMember, SandboxCheckpointReceipt

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from cloud_agent_host.container.chat_sandbox import ChatSandboxInspection, ChatSandboxSpec
    from cloud_agent_host.member_manifest import SharedMemberManifest

logger = logging.getLogger("cloud_agent_host.sandbox_checkpoints")


class SandboxCheckpointError(SandboxError):
    """A checkpoint could not be captured or its archive was malformed."""


class CheckpointTooLarge(SandboxCheckpointError, ArchiveExportTooLarge):
    """What a sandbox holds besides its image is over the checkpoint's limits."""

    def __init__(self) -> None:
        super().__init__("sandbox checkpoint exceeds the archive size limit")


class CheckpointArchiveInvalid(SandboxCheckpointError):
    """A stored archive is not what its record says; retrying cannot help."""


class CheckpointNotLoaded(SandboxCheckpointError):
    """An archive that is what its record says could not become an image on this host."""


class CheckpointHasNoRoom(CheckpointNotLoaded):
    """Docker's disk could not take the image of an archive that is what its record says."""


class OwedCheckpoint(BaseModel):
    """The checkpoint of one run, from soon after its start until it was taken or given up.

    It outlives the manager. One that takes over after a kill knows neither the start fence of the
    run nor how far each chat got.
    """

    model_config = ConfigDict(frozen=True)

    sandbox_id: str
    generation: int
    container_id: str
    #: When Docker started the run this stop ended. A later start ends the debt.
    started_at: str = Field(..., min_length=1)
    start_seq: int = Field(..., ge=0)
    members: tuple[SandboxCheckpointMember, ...]
    #: How many restarted managers have begun this checkpoint.
    recoveries: int = 0


def checkpoint_members(
    members: Iterable[SharedMemberManifest | SandboxCheckpointMember],
) -> tuple[SandboxCheckpointMember, ...]:
    """How far each chat of a group got, as its checkpoint records it."""
    return tuple(
        SandboxCheckpointMember(
            thread_id=member.thread_id,
            native_session_id=member.native_session_id,
            last_settled_job_id=member.last_settled_job_id,
            context_status=member.context_status,
        )
        for member in members
    )


class SandboxCheckpointStore:
    """Keep the latest checkpoint receipt of each sandbox on broker-private disk.

    The heartbeat repeats the latest receipt until the group is gone. One that cannot be read is
    reported as absent rather than failing the listing that carries it. Beside it is the checkpoint
    a sandbox still owes.
    """

    def __init__(self, root: Path) -> None:
        self._root = root
        self._lock = threading.Lock()
        #: The run of each sandbox whose stop has said what it owes, which is the last word.
        self._stopping: dict[str, tuple[str, str]] = {}

    def _path(self, sandbox_id: str) -> Path:
        name = hashlib.sha256(sandbox_id.encode("utf-8")).hexdigest()
        return self._root / f"{name}.json"

    def save(self, receipt: SandboxCheckpointReceipt) -> None:
        """Atomically replace the sandbox's latest receipt."""
        payload = json.dumps(receipt.as_dict(), sort_keys=True, separators=(",", ":")).encode()
        with self._lock:
            self._root.mkdir(mode=0o700, parents=True, exist_ok=True)
            target = self._path(receipt.sandbox_id)
            # Strict: no receipt is reported until its file and directory entry are durable.
            atomic_replace_bytes(target, payload, directory_sync="strict")

    def latest(self, sandbox_id: str) -> SandboxCheckpointReceipt | None:
        """Return the sandbox's latest receipt, or ``None`` when there is none."""
        path = self._path(sandbox_id)
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            return None
        except OSError:
            logger.warning(
                "sandbox checkpoint receipt could not be read",
                extra={"event": "sandbox_checkpoint_receipt_unreadable"},
            )
            return None
        try:
            receipt = SandboxCheckpointReceipt.from_dict(json.loads(raw))
        except (ValueError, SandboxCheckpointError):
            logger.warning(
                "sandbox checkpoint receipt is invalid",
                extra={"event": "sandbox_checkpoint_receipt_invalid"},
            )
            return None
        return receipt if receipt.sandbox_id == sandbox_id else None

    def _owed_path(self, sandbox_id: str) -> Path:
        return self._path(sandbox_id).with_suffix(".owed.json")

    def owe(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        members: Iterable[SharedMemberManifest | SandboxCheckpointMember],
        *,
        start_seq: int,
        recoveries: int = 0,
        before_its_stop: bool = False,
    ) -> bool:
        """Record the checkpoint of this run; ``False`` when it could not be made durable.

        One recorded ``before_its_stop`` may have been read before the stop began, so it never
        replaces what the stop recorded.
        """
        run = (inspection.container_id, inspection.started_at)
        try:
            owed = OwedCheckpoint(
                sandbox_id=spec.sandbox_id,
                generation=spec.generation,
                container_id=inspection.container_id,
                started_at=inspection.started_at,
                start_seq=start_seq,
                members=checkpoint_members(members),
                recoveries=recoveries,
            )
            with self._lock:
                if not before_its_stop:
                    self._stopping[spec.sandbox_id] = run
                elif self._stopping.get(spec.sandbox_id) == run:
                    return True
                self._root.mkdir(mode=0o700, parents=True, exist_ok=True)
                atomic_replace_bytes(
                    self._owed_path(spec.sandbox_id),
                    owed.model_dump_json().encode(),
                    directory_sync="strict",
                )
        except (OSError, ValueError) as exc:
            # A run is tried again and again, and its recorder says so once.
            logger.log(
                logging.DEBUG if before_its_stop else logging.WARNING,
                "sandbox checkpoint could not be recorded as owed",
                extra={
                    "event": "sandbox_checkpoint_owed_unrecorded",
                    "sandbox_id": spec.sandbox_id,
                    "error_type": type(exc).__name__,
                },
            )
            return False
        return True

    def owed(
        self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection
    ) -> OwedCheckpoint | None:
        """What this exact container owes for its last run, unless it has started again."""
        try:
            owed = self._read_owed(spec.sandbox_id)
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            logger.warning(
                "owed sandbox checkpoint could not be read",
                extra={
                    "event": "sandbox_checkpoint_owed_unreadable",
                    "sandbox_id": spec.sandbox_id,
                    "error_type": type(exc).__name__,
                },
            )
            return None
        run = (spec.sandbox_id, spec.generation, inspection.container_id, inspection.started_at)
        if run != (owed.sandbox_id, owed.generation, owed.container_id, owed.started_at):
            return None
        return owed

    def owed_unreadable(self, sandbox_id: str) -> bool:
        """Whether a sandbox has a record of an owed checkpoint that cannot be read."""
        try:
            self._read_owed(sandbox_id)
        except FileNotFoundError:
            return False
        except (OSError, ValueError):
            return True
        return False

    def _read_owed(self, sandbox_id: str) -> OwedCheckpoint:
        return OwedCheckpoint.model_validate_json(self._owed_path(sandbox_id).read_bytes())

    def not_begun(self, begun: OwedCheckpoint, before: OwedCheckpoint) -> None:
        """Put back the record a retry changed when it began, unless the debt has changed since."""
        with self._lock:
            if self._records(begun):
                with contextlib.suppress(OSError):
                    atomic_replace_bytes(
                        self._owed_path(begun.sandbox_id),
                        before.model_dump_json().encode(),
                        directory_sync="strict",
                    )

    def settle_begun(self, begun: OwedCheckpoint) -> bool:
        """As :meth:`settle`, for a retry: a later stop's debt stays. Whether it was the retry's."""
        with self._lock:
            if not self._records(begun):
                return False
            with contextlib.suppress(OSError):
                self._owed_path(begun.sandbox_id).unlink()
            return True

    def _records(self, owed: OwedCheckpoint) -> bool:
        """Whether the sandbox's record is exactly ``owed``; the caller holds the lock."""
        try:
            raw = self._owed_path(owed.sandbox_id).read_bytes()
            return OwedCheckpoint.model_validate_json(raw) == owed
        except (OSError, ValueError):
            return False

    def owes_nothing(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> None:
        """Forget the record of a container that runs on, unless its stop has said what it owes."""
        run = (inspection.container_id, inspection.started_at)
        with self._lock, contextlib.suppress(OSError):
            if self._stopping.get(spec.sandbox_id) != run:
                self._owed_path(spec.sandbox_id).unlink()

    def stops_owing_nothing(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> None:
        """Forget the record of a run at its stop, which is the last word on what the run owes."""
        with self._lock, contextlib.suppress(OSError):
            self._stopping[spec.sandbox_id] = (inspection.container_id, inspection.started_at)
            self._owed_path(spec.sandbox_id).unlink()

    def settle(self, sandbox_id: str) -> None:
        """Forget what a sandbox owes: it was stored, it failed, or its container is gone."""
        with self._lock, contextlib.suppress(OSError):
            self._owed_path(sandbox_id).unlink()
