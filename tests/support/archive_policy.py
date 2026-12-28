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
    """Each missing hook behaves as that transition has no archive."""

    on_stopped: Hook | None
    on_prepare_final: Hook | None
    on_invalidate_final: Hook | None
    on_markerless_final: Hook | None
    on_prepare_start: Hook | None
    on_started: Hook | None
    on_restore_checkpoint: Hook | None
    on_environment_snapshot: Hook | None
    on_checkpoint_seq: Hook | None
    on_forget: Hook | None

    def prepare_final(self, spec, inspection, members, *, start_seq) -> None:
        if self.on_prepare_final is not None:
            self.on_prepare_final(spec, inspection)

    def record_run(self, spec, inspection, members, *, start_seq) -> bool:
        return True

    def stopped(self, spec, inspection, members, *, start_seq, checkpoint_later) -> None:
        if self.on_stopped is None:
            return
        if "start_seq" in inspect.signature(self.on_stopped).parameters:
            self.on_stopped(spec, inspection, members, start_seq=start_seq)
        else:
            self.on_stopped(spec, inspection, members)

    def invalidate_final(self, spec, inspection) -> None:
        if self.on_invalidate_final is None:
            raise SandboxError("no skipped final can be recorded")
        self.on_invalidate_final(spec, inspection)

    def markerless_final(self, spec, inspection) -> bool:
        if self.on_markerless_final is None:
            return False
        return self.on_markerless_final(spec, inspection)

    def prepare_start(self, spec, inspection) -> None:
        if self.on_prepare_start is not None:
            self.on_prepare_start(spec, inspection)

    def started(self, spec, inspection) -> None:
        if self.on_started is not None:
            self.on_started(spec, inspection)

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

    def owes_only_checkpoint(self, spec, inspection) -> bool:
        return False

    def checkpoints_due(self) -> list[str]:
        return []

    def retry_checkpoint(self, spec, inspection, retry) -> None:
        raise AssertionError("no checkpoint is due")

    def checkpoint_not_begun(self, spec, container_id, error_type) -> None:
        raise AssertionError("no checkpoint is due")

    def finals_waiting_for_space(self, container_ids) -> frozenset[str]:
        return frozenset()

    def final_waits_for_space(self, container_id) -> bool:
        return False

    def forget(self, sandbox_id, *, before=None) -> None:
        if self.on_forget is not None:
            self.on_forget(sandbox_id, before)


def archives_turned_off() -> _Hooks:
    """What the archive controller answers while an admin has archives turned off."""
    return archive_hooks(
        invalidate_final=lambda _spec, _inspection: None,
        markerless_final=lambda _spec, _inspection: True,
    )


def archive_hooks(
    *,
    stopped: Hook | None = None,
    prepare_final: Hook | None = None,
    invalidate_final: Hook | None = None,
    markerless_final: Hook | None = None,
    prepare_start: Hook | None = None,
    started: Hook | None = None,
    restore_checkpoint: Hook | None = None,
    environment_snapshot: Hook | None = None,
    checkpoint_seq: Hook | None = None,
    forget: Hook | None = None,
) -> _Hooks:
    """A policy that calls exactly the hooks given, as the supervisor's old keywords did."""
    return _Hooks(
        on_stopped=stopped,
        on_prepare_final=prepare_final,
        on_invalidate_final=invalidate_final,
        on_markerless_final=markerless_final,
        on_prepare_start=prepare_start,
        on_started=started,
        on_restore_checkpoint=restore_checkpoint,
        on_environment_snapshot=environment_snapshot,
        on_checkpoint_seq=checkpoint_seq,
        on_forget=forget,
    )


_HOOK_NAMES = frozenset(inspect.signature(archive_hooks).parameters)


def hooked_supervisor(manager: Any, **options: Any) -> SharedChatSessionSupervisor:
    """A supervisor whose policy is the :func:`archive_hooks` named among ``options``.

    With none named its archives are turned off, as an admin can have them.
    """
    hooks = {name: options.pop(name) for name in _HOOK_NAMES & options.keys()}
    policy = archive_hooks(**hooks) if hooks else archives_turned_off()
    return SharedChatSessionSupervisor(manager, archive_policy=policy, **options)
