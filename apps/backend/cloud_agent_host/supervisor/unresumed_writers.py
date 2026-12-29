"""Freeze and thaw a group's workspace writers, and remember a thaw that could not finish.

A chat must not go on beside processes that a freeze stopped and nothing resumed: a server among
them would accept connections and never answer, without any error. So the group keeps the freeze's
manifest, and every activation and environment preparation first finishes that thaw, or fails.
"""

from __future__ import annotations

import logging
import secrets
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cloud_agent_host.container.chat_sandbox_writers import WritersStillStopped
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.supervisor.group_lifecycle import Operation
from cloud_agent_host.supervisor.group_lifecycle_state import ExclusiveHolder

logger = logging.getLogger("cloud_agent_host.shared_session_supervisor")

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
    from cloud_agent_host.supervisor.shared_session_state import SharedSessionState, _Group

#: How long a freeze waits for a program of the workspace history, whose own limits are shorter.
CAPTURE_END_S = 60.0


@dataclass(frozen=True)
class UnresumedWriters:
    """A freeze whose processes may still be stopped, in one boot of one container."""

    manifest: str
    slots: tuple[int, ...]
    container_id: str
    started_at: str


def wait_for_capture(state: SharedSessionState, group: _Group) -> None:
    """Wait until no program of the history runs. The caller holds the exclusive workspace."""
    with state.lock:
        state.wait_while_locked(
            lambda: "the workspace is being saved" if group.history.running else None,
            deadline=time.monotonic() + CAPTURE_END_S,
        )


def freeze_writers(
    state: SharedSessionState,
    group: _Group,
    spec: ChatSandboxSpec,
    *,
    slots: list[int],
    expected_container_id: str,
) -> str:
    """Stop the workspace's writers for the caller, which holds the exclusive workspace.

    First a capture in progress ends: it runs as one of the users this stops.
    """
    wait_for_capture(state, group)
    try:
        return state.manager.freeze_shared_writers(
            spec,
            slot_ids=slots,
            token=secrets.token_hex(16),
            expected_container_id=expected_container_id,
        )
    except WritersStillStopped as exc:
        _remember(state, group, exc, slots, expected_container_id)
        raise


def thaw_writers(
    state: SharedSessionState,
    group: _Group,
    *,
    slots: list[int],
    manifest: str,
    expected_container_id: str,
    require_exact_census: bool = True,
) -> None:
    """Resume what :func:`freeze_writers` stopped."""
    try:
        state.manager.thaw_shared_writers(
            group.spec,
            slot_ids=slots,
            manifest=manifest,
            require_exact_census=require_exact_census,
            expected_container_id=expected_container_id,
        )
    except WritersStillStopped as exc:
        _remember(state, group, exc, slots, expected_container_id)
        raise


def _remember(
    state: SharedSessionState,
    group: _Group,
    exc: WritersStillStopped,
    slots: list[int],
    container_id: str,
) -> None:
    with state.lock:
        group.unresumed_writers = UnresumedWriters(
            exc.manifest, tuple(slots), container_id, group.inspection.started_at
        )


def finish_thaw(state: SharedSessionState, group: _Group, *, until: float | None = None) -> None:
    """Resume what an earlier thaw of ``group`` left stopped, or raise.

    It holds the exclusive workspace meanwhile, so that no other freeze begins. What is not done
    at ``until``, on the monotonic clock, stays owed for the next try.
    """
    with state.lock:
        owed = group.unresumed_writers
        if owed is None:
            return
    current = state.manager.inspect(group.spec.container_name)
    with state.lock:
        if group.unresumed_writers is not owed:
            return
        if (
            current is None
            or not current.running
            or (current.container_id, current.started_at) != (owed.container_id, owed.started_at)
        ):
            # The processes ended with their boot.
            group.unresumed_writers = None
            return
        group.lifecycle.admit(Operation.MUTATION)
        hold = group.life.begin_exclusive_locked(ExclusiveHolder.ENVIRONMENT)
    try:
        # Any other error of this old freeze comes after its processes were resumed.
        try:
            state.manager.thaw_shared_writers(
                group.spec,
                slot_ids=list(owed.slots),
                manifest=owed.manifest,
                require_exact_census=False,
                expected_container_id=owed.container_id,
                until=until,
            )
        except WritersStillStopped:
            raise
        except SandboxError:
            logger.info(
                "sandbox_unfinished_thaw_ended: sandbox_id=%s", group.spec.sandbox_id, exc_info=True
            )
        with state.lock:
            group.unresumed_writers = None
    finally:
        with state.lock:
            group.life.end_exclusive_locked(hold)
            state.arm_idle_if_quiescent(group)
