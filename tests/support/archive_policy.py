"""An archive policy built from the individual hooks a supervisor test needs."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor
from cloud_agent_shared.errors import SandboxError

Hook = Callable[..., Any]


@dataclass(frozen=True)
class _Hooks:
    """Each missing hook behaves as that transition has no checkpoint."""

    on_stopped: Hook | None
    on_owe_checkpoint: Hook | None
    on_drop_checkpoint: Hook | None
    on_leave_checkpoint: Hook | None
    on_started: Hook | None
    on_restore_checkpoint: Hook | None
    on_environment_snapshot: Hook | None
    on_checkpoint_seq: Hook | None
    on_forget: Hook | None

    def owe_checkpoint(self, spec, inspection, members, *, start_seq) -> None:
        if self.on_owe_checkpoint is not None:
            self.on_owe_checkpoint(spec, inspection)

    def record_run(self, spec, inspection, members, *, start_seq) -> bool:
        return True

    def take_checkpoint(self, spec, inspection, members, *, start_seq, later) -> None:
        if self.on_stopped is None:
            return
        if "start_seq" in inspect.signature(self.on_stopped).parameters:
            self.on_stopped(spec, inspection, members, start_seq=start_seq)
        else:
            self.on_stopped(spec, inspection, members)

    def leave_checkpoint(self, spec, inspection) -> None:
        if self.on_leave_checkpoint is not None:
            self.on_leave_checkpoint(spec, inspection)

    def drop_checkpoint(self, spec, inspection) -> None:
        if self.on_drop_checkpoint is not None:
            self.on_drop_checkpoint(spec, inspection)

    def started(self, sandbox_id) -> None:
        if self.on_started is not None:
            self.on_started(sandbox_id)

    def restore_checkpoint(self, sandbox_id, restore) -> str:
        if self.on_restore_checkpoint is None:
            raise SandboxError("sandbox archives are disabled; a checkpoint cannot be restored")
        return self.on_restore_checkpoint(sandbox_id, restore)

    def environment_snapshot(self, snapshot) -> str:
        if self.on_environment_snapshot is None:
            raise SandboxError("sandbox checkpoints are disabled; snapshots are unavailable")
        return self.on_environment_snapshot(snapshot)

    def checkpoint_seq(self, spec, inspection) -> int | None:
        if self.on_checkpoint_seq is None:
            return None
        return self.on_checkpoint_seq(spec, inspection)

    def checkpoints_due(self) -> list[str]:
        return []

    def retry_checkpoint(self, spec, inspection, retry) -> None:
        raise AssertionError("no checkpoint is due")

    def checkpoint_not_begun(self, spec, container_id, error_type) -> None:
        raise AssertionError("no checkpoint is due")

    def forget(self, sandbox_id) -> None:
        if self.on_forget is not None:
            self.on_forget(sandbox_id)


def archives_turned_off() -> _Hooks:
    """What the archive controller does while an admin has archives turned off: nothing."""
    return archive_hooks()


def archive_hooks(
    *,
    stopped: Hook | None = None,
    owe_checkpoint: Hook | None = None,
    drop_checkpoint: Hook | None = None,
    leave_checkpoint: Hook | None = None,
    started: Hook | None = None,
    restore_checkpoint: Hook | None = None,
    environment_snapshot: Hook | None = None,
    checkpoint_seq: Hook | None = None,
    forget: Hook | None = None,
) -> _Hooks:
    """A policy that calls exactly the hooks given; ``stopped`` takes a clean stop's checkpoint."""
    return _Hooks(
        on_stopped=stopped,
        on_owe_checkpoint=owe_checkpoint,
        on_drop_checkpoint=drop_checkpoint,
        on_leave_checkpoint=leave_checkpoint,
        on_started=started,
        on_restore_checkpoint=restore_checkpoint,
        on_environment_snapshot=environment_snapshot,
        on_checkpoint_seq=checkpoint_seq,
        on_forget=forget,
    )


_HOOK_NAMES = frozenset(inspect.signature(archive_hooks).parameters)


def hooked_supervisor(manager: Any, **options: Any) -> SharedChatSessionSupervisor:
    """A supervisor whose policy is the :func:`archive_hooks` named among ``options``."""
    hooks = {name: options.pop(name) for name in _HOOK_NAMES & options.keys()}
    return SharedChatSessionSupervisor(manager, archive_policy=archive_hooks(**hooks), **options)
