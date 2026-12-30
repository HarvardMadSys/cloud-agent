"""The records and member-side steps of a shared sandbox's stop."""

from __future__ import annotations

import contextlib
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from cloud_agent_host.supervisor.shared_session_state import SharedSessionState, _Group, _Member

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox import (
        ChatSandboxInspection,
        ChatSandboxManager,
        ChatSandboxSpec,
    )
    from cloud_agent_host.member_manifest import SharedMemberManifest
    from cloud_agent_host.supervisor.group_lifecycle_controller import StoppedFinal, StopReason
    from cloud_agent_host.supervisor.group_lifecycle_state import Hold

logger = logging.getLogger("cloud_agent_host.shared_session_supervisor")


@dataclass
class StopPlan:
    """What a stop decided under the lock: the stop it holds and which way it goes."""

    blocked: bool = False
    retry_pending: bool = False
    quarantine_unreadable: bool = False
    #: A never-started container is cleaned up without a final archive.
    created_cleanup: bool = False
    stop: Hold | None = None


@dataclass(frozen=True)
class Detached:
    """What a clean stop took from its members, flushed and released outside the lock."""

    transports: list[Any]
    observations: list[tuple[ChatSandboxSpec, Any]]
    interrupted_turn_locks: list[Any]
    archive_members: tuple[SharedMemberManifest, ...]
    expected_container_id: str


@dataclass(frozen=True)
class StopRequest:
    """Who asked for a stop, why, and how its final archive is to be handled."""

    requested: _Member
    reason: StopReason
    defer_archive: bool
    hand_off: bool


@dataclass
class StopProgress:
    """How far a clean stop got, so a failure can record what it left behind."""

    inspection: ChatSandboxInspection | None = None
    final: StoppedFinal | None = None


def detach_members_locked(group: _Group, reason: StopReason) -> Detached:
    """Take a clean stop's members off their transports, turns and leases."""
    group.life.advance_generation_locked()
    group.operation_tokens.clear()
    group.terminal_tokens.clear()
    group.history.container_stopped()
    transports = [
        member.transport for member in group.members.values() if member.transport is not None
    ]
    observations = [
        (group.spec, member.observer_cursor)
        for member in group.members.values()
        if member.observer_cursor is not None
    ]
    interrupted_turn_locks: list[Any] = []
    for member in group.members.values():
        if member.current_turn is not None and member.turn_lock.locked():
            interrupted_turn_locks.append(member.turn_lock)
        member.transport = None
        member.clear_turn()
        member.lease_token = None
        member.lease_owner = None
    mark_members_stopped_locked(group, reason)
    return Detached(
        transports=transports,
        observations=observations,
        interrupted_turn_locks=interrupted_turn_locks,
        archive_members=SharedSessionState.archive_members_locked(group),
        expected_container_id=group.inspection.container_id,
    )


def release_detached(
    manager: ChatSandboxManager, group: _Group, detached: Detached
) -> Exception | None:
    """Close the detached transports and observations; the first close failure, if any.

    This runs before the Docker stop, so each runtime can flush its own session history.
    """
    flush_error: Exception | None = None
    for transport in detached.transports:
        try:
            transport.close()
        except Exception as exc:
            if flush_error is None:
                flush_error = exc
            logger.exception(
                "native transport close failed before sandbox final archive",
                extra={
                    "event": "sandbox_native_history_flush_failed",
                    "sandbox_id": group.spec.sandbox_id,
                    "generation": group.spec.generation,
                },
            )
    for spec, cursor in detached.observations:
        with contextlib.suppress(Exception):
            manager.finish_guest_observation(spec, cursor)
    for turn_lock in detached.interrupted_turn_locks:
        with contextlib.suppress(RuntimeError):
            turn_lock.release()
    return flush_error


def mark_members_stopped_locked(group: _Group, reason: StopReason) -> None:
    """Mark every member stopped, or lost, and drop the idle deadline."""
    for member in group.members.values():
        if reason == "lost":
            member.lose()
        else:
            member.resident_state = "stopped"
    group.idle_deadline = None
