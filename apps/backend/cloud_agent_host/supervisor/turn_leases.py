"""What the supervisor knows of the turn behind a lease, by the lease's token."""

from __future__ import annotations

import contextlib
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from cloud_agent_host.supervisor.shared_session_state import SharedSessionState, _Group


#: How the token begins under which terminals are resumed, among a group's ``operation_tokens``.
_RESUME_TOKEN = "resume."
#: How long an environment preparation waits for such a resume before it is refused as busy.
RESUME_WAIT_S = 5.0


def wait_for_resume_locked(state: SharedSessionState, group: _Group) -> None:
    """Wait a little while terminals of ``group`` are resumed: nobody asked for that."""
    ends_at = time.monotonic() + RESUME_WAIT_S
    while any(token.startswith(_RESUME_TOKEN) for token in group.operation_tokens):
        if (left := ends_at - time.monotonic()) <= 0:
            return
        state.condition.wait(timeout=left)


class TurnLeases:
    """Reads the leases of the members."""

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

    @contextlib.contextmanager
    def ended(
        self, thread_id: str, token: str, retry: Callable[[], None]
    ) -> Iterator[Callable[[], bool] | None]:
        """``None`` unless the turn has no lease and no step at work, and no other has the lease.

        Otherwise the block counts as an operation on the workspace: whoever takes the workspace to
        stop its writers waits for the block first. The value tells the block whether to go on,
        which it asks before each part of its work: not once somebody waits.

        If the workspace is taken now or then, ``retry`` is called at its release, once for the
        chat, as :meth:`GroupLifecycleState.at_release_locked` says.
        """
        resuming = _RESUME_TOKEN + token
        with self._state.lock:
            group = self._state.members.get(thread_id)
            if group is None:
                over = True
            else:
                over = group.members[thread_id].lease_token is None and not self.at_work(
                    thread_id, token
                )
                if group.life.exclusive is not None:
                    group.life.at_release_locked(thread_id, retry)
                if over:
                    group.operation_tokens[resuming] = thread_id

        def go_on() -> bool:
            with self._state.lock:
                if group is None or group.life.exclusive is None:
                    return True
                group.life.at_release_locked(thread_id, retry)
                return False

        try:
            yield go_on if over else None
        finally:
            if over and group is not None:
                with self._state.lock:
                    group.operation_tokens.pop(resuming, None)
                    self._state.condition.notify_all()
                    self._state.arm_idle_if_quiescent(group)
