"""What the supervisor knows of the turn behind a lease, by the lease's token."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from cloud_agent_host.supervisor.shared_session_state import SharedSessionState


class TurnLeases:
    """Reads the leases of the members. It changes nothing."""

    def __init__(self, state: SharedSessionState) -> None:
        self._state = state

    def origin(self, thread_id: str, token: str) -> str:
        """The origin of the member's group; raises unless ``token`` leases the member."""
        with self._state.lock:
            group, _ = self._state.leased_member(thread_id, token)
            return group.spec.thread_id

    def holds(self, thread_id: str, token: str) -> bool:
        """Whether ``token`` leases the member now."""
        with self._state.lock:
            group = self._state.members.get(thread_id)
            return group is not None and group.members[thread_id].lease_token == token

    def at_work(self, thread_id: str, token: str) -> bool:
        """Whether a step that this host runs for the turn may still write to the workspace.

        Such a step can outlast the request for it, and the lease. What the turn's own process
        runs through Docker is not known here.
        """
        with self._state.lock:
            group = self._state.members.get(thread_id)
            return group is not None and (
                group.life.exclusive is not None or token in group.operation_tokens
            )

    def is_over(self, thread_id: str, token: str) -> bool:
        """Whether the turn has no lease and no step at work, and no other turn has the lease."""
        with self._state.lock:
            group = self._state.members.get(thread_id)
            leased = group is not None and group.members[thread_id].lease_token is not None
            return not leased and not self.at_work(thread_id, token)
