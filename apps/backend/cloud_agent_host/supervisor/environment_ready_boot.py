"""Answer an environment boot that is already prepared, without a start or a proof."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent_host.container.retained_backend import RetainedChatBackend
from cloud_agent_host.environment_preparation import prepared_in
from cloud_agent_host.session_lifecycle import SessionBusy
from cloud_agent_host.supervisor.group_lifecycle import Operation

if TYPE_CHECKING:
    from cloud_agent_host.supervisor.shared_session_state import SharedSessionState, _Group


def ready_boot(
    state: SharedSessionState,
    thread_id: str,
    environment: Any,
    preparer: Any,
    activation_owner: str | None,
) -> dict[str, Any] | None:
    """This exact boot's ready receipt, or ``None`` to prepare in full.

    Whatever runs in the guest next proves the network itself, so this needs
    neither the start nor the proof of the full path. It needs the group's exact
    container, running the boot the receipt prepared, read after the receipt,
    while the group's inspection, member, lease and lifecycle are the ones the
    reads began under: a start finishing meanwhile replaces that inspection
    without a new lifecycle generation, and its boot is then the one to prepare.
    """
    with state.lock:
        group, member = state.member(thread_id)
        observed = group.inspection
        generation = group.life.generation
        if not observed.running or not _admitted(group):
            return None
    try:
        backend = RetainedChatBackend(state.manager, group.spec)
        receipt = preparer.status(backend, environment.binding_id)
        if not receipt.get("ready") or receipt.get("container_id") != observed.container_id:
            return None
        current = state.manager.inspect(group.spec.container_name)
    except Exception:
        return None
    with state.lock:
        if (
            current is None
            or current.container_id != observed.container_id
            or not prepared_in(receipt, current)
            or group.inspection != observed
            or state.members.get(thread_id) is not group
            or group.members.get(thread_id) is not member
            or group.life.generation != generation
            or (activation_owner is not None and member.lease_token != activation_owner)
            or not _admitted(group)
        ):
            return None
        state.accept_inspection_locked(group, current)
    return receipt


def _admitted(group: _Group) -> bool:
    """Whether the group is still its container's, started cleanly, and open to mutations."""
    if group.life.container_lost or group.life.last_start_failed:
        return False
    try:
        group.lifecycle.admit(Operation.MUTATION)
    except SessionBusy:
        return False
    return True
