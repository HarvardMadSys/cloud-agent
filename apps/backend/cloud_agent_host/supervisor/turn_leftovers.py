"""What a turn may leave running in its member's slot, and what ends with it."""

from __future__ import annotations

import contextlib
import logging
from typing import TYPE_CHECKING

from cloud_agent_host.container.chat_sandbox_models import MEMBER_UID_BASE
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.drivers import CommandsLeft

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
    from cloud_agent_host.drivers import DialectRuntime
    from cloud_agent_host.resident.resident_transport import ResidentTransport
    from cloud_agent_host.supervisor.shared_session_state import _Group

logger = logging.getLogger("cloud_agent_host.shared_session_supervisor")


def known_to_have_ended(transport: ResidentTransport[DialectRuntime] | None) -> bool:
    """Whether a turn's CLI has ended for certain.

    Without a transport nothing is known: its residency was lost, and a newer CLI may run.
    """
    with contextlib.suppress(Exception):
        return transport is not None and not transport.alive
    return False


def enforce_activation_boundary(
    manager: ChatSandboxManager,
    group: _Group,
    thread_id: str,
    *,
    slot_id: int,
    activation_processes: tuple[tuple[int, int], ...] | None,
    resident_processes: tuple[tuple[int, int], ...] | None,
    commands_left: CommandsLeft,
    cli_ended: bool,
) -> Exception | None:
    """Reap the member's leftover processes and normalize its files.

    Commands the turn says it left in the background and an open sign-in keep running. Once the
    CLI has ended no command does, those of earlier turns included: spared by the census alone,
    one that starts processes of its own would hold up the reaper until it gives up. Returns
    the failure: the caller must still detach the turn before it fails closed.
    """
    try:
        if activation_processes is None:
            raise SandboxError("member activation process baseline is missing")
        if cli_ended:
            manager.reap_member_processes_except(
                group.spec,
                slot_id=slot_id,
                user_uid=MEMBER_UID_BASE + slot_id,
                user_gid=manager.backend.gid,
                baseline=(),
                # A sign-in in the Terminal stays, also one from before the first prompt, which
                # the census names beside the CLI. The CLI itself has ended.
                resident=(),
            )
        elif commands_left is CommandsLeft.NONE or resident_processes is None:
            manager.reap_member_processes_except(
                group.spec,
                slot_id=slot_id,
                user_uid=MEMBER_UID_BASE + slot_id,
                user_gid=manager.backend.gid,
                baseline=activation_processes,
                resident=resident_processes,
            )
        else:
            manager.reap_member_processes_leaving_commands(
                group.spec,
                slot_id=slot_id,
                user_uid=MEMBER_UID_BASE + slot_id,
                user_gid=manager.backend.gid,
                resident=resident_processes,
                baseline=activation_processes,
                started_too=commands_left is CommandsLeft.ALL,
            )
        manager.files.normalize_member_files(
            group.spec,
            slot_id=slot_id,
            user_uid=MEMBER_UID_BASE + slot_id,
            user_gid=manager.backend.gid,
        )
    except Exception as exc:
        logger.warning(
            "shared member activation boundary failed for %s: %s",
            thread_id,
            exc,
            extra={
                "event": "shared_member_activation_boundary_failed",
                "thread_id": thread_id,
                "resident_slot_id": slot_id,
            },
            exc_info=True,
        )
        return exc
    return None
