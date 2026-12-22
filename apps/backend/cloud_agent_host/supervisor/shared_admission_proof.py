"""A workspace operation's admission may stand on its group's recent network proof.

Proving the group network is most of what a file read on a running container
costs, and the browser asks for many in a row. An operation may stand on a proof
for :data:`TURN_NETWORK_PROOF_S`, as a turn's commands do, but only one that an
admission of this group made in this lifecycle generation, and that
:func:`~cloud_agent_host.container.chat_sandbox_exec.standing_network_proof`
still accepts for a fresh inspection of the exact container. Every other
admission check runs as usual. Terminal admissions, preparations and turns
always prove again.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from cloud_agent_host.container.chat_sandbox_exec import standing_network_proof
from cloud_agent_host.container.retained_backend import TURN_NETWORK_PROOF_S

if TYPE_CHECKING:
    from cloud_agent_host.supervisor.group_lifecycle_controller import GroupLifecycleController
    from cloud_agent_host.supervisor.shared_session_state import _Group, _SameRun


def admit_running(
    lifecycle: GroupLifecycleController,
    group: _Group,
    *,
    start_seq: int | _SameRun | None,
    reuse: bool,
) -> float:
    """Start the group if stopped and prove its network, or stand on a proof that holds.

    Returns when the proof the admission stands on began (monotonic).
    """
    with lifecycle.state.lock:
        generation = group.life.generation
        recorded = group.network_proof
        reuse = reuse and not group.life.last_start_failed
    if reuse and recorded is not None and recorded[0] == generation:
        standing = _standing_proof(lifecycle, group, generation)
        if standing is not None:
            return standing
    proved_from = time.monotonic()
    lifecycle.ensure_running(group, start_seq=start_seq)
    with lifecycle.state.lock:
        group.network_proof = (generation, proved_from)
    return proved_from


def _standing_proof(
    lifecycle: GroupLifecycleController, group: _Group, generation: int
) -> float | None:
    """When the proof the running container may still be admitted on began, if any."""
    current = lifecycle.state.manager.inspect(group.spec.container_name)
    if current is None:
        return None
    proved_from = standing_network_proof(
        lifecycle.state.manager, group.spec, current, max_age_s=TURN_NETWORK_PROOF_S
    )
    if proved_from is None:
        return None
    with lifecycle.state.lock:
        if group.life.generation != generation or group.life.last_start_failed:
            return None
        # The group's identity fence: a different container is lost, as on a start.
        lifecycle.state.accept_inspection_locked(group, current)
        group.network_proof = (generation, proved_from)
    return proved_from


def backend_proved_at(group: _Group, network_proved_at: float | None) -> float | None:
    """The proof time an admitted operation's backend stands on: never after its admission's."""
    recorded = group.network_proof
    if network_proved_at is None or recorded is None:
        return network_proved_at
    return min(network_proved_at, recorded[1])
