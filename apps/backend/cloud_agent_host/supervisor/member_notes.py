"""The notes a leased member's CLI keeps, without those that hold another member's secret."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent_host.container.chat_sandbox_models import MEMBER_UID_BASE
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.launch.facets import launch_secrets
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.native_memories import read_native_memories
from cloud_agent_host.session_lifecycle import SessionBusy
from cloud_agent_shared.secret_redaction import SecretRedactor, merged_secrets

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
    from cloud_agent_host.supervisor.shared_session_state import SharedSessionState
    from cloud_agent_shared.native_memories import NativeMemoryNote

logger = get_logger("cloud_agent_host.runner")


def leased_member_notes(
    state: SharedSessionState, manager: ChatSandboxManager, thread_id: str, token: str
) -> list[NativeMemoryNote]:
    """The notes of a leased member's CLI, read as the member between its turns.

    They are read outside the lock: the lease keeps every other turn off the member. The
    directory is the whole group's and the runner masks only its own claim's secrets, so a note
    holding any live member's launch secret is left out here.
    """
    with state.lock:
        group, member = state.leased_member(thread_id, token)
        if member.current_turn is not None:
            raise SessionBusy("cannot read a member's notes while its turn is running")
        transport = member.transport
        if transport is None:
            raise SandboxError("no process of this member is running")
        launch, spec = transport.launch, group.spec
        group_secrets = merged_secrets(
            *(
                launch_secrets(other.transport.launch)
                for other in group.members.values()
                if other.transport is not None
            )
        )
    notes = read_native_memories(
        manager,
        spec,
        runtime_id=launch.runtime_id,
        user_uid=MEMBER_UID_BASE + launch.slot_id,
        user_gid=manager.backend.gid,
    )
    if not group_secrets:
        return notes
    redactor = SecretRedactor(group_secrets)
    kept = [
        note
        for note in notes
        if redactor.text(note.content) == note.content and redactor.text(note.name) == note.name
    ]
    if len(kept) < len(notes):
        logger.info(
            "sandbox notes holding a member's secret were left out",
            extra={
                "event": "native_memories_withheld",
                "thread_id": thread_id,
                "withheld": len(notes) - len(kept),
            },
        )
    return kept
