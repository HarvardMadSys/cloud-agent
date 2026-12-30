"""The terminals that turns keep suspended, by the lease under which each turn asked.

The terminals must not go on while anything of the turn may still write to the workspace. So a
turn's suspension ends only when the turn itself says that it is done with the workspace:

- it resumes the terminals, once the workspace is prepared,
- or it settles or abandons its lease. That counts too if the supervisor has ended the lease before
  and refuses the request,
- and in both cases no step that the sandbox manager runs for it is at work any more, and nothing
  else holds the workspace. If it is held as the turn gives its lease back, the suspension ends
  when it is released.

It also ends when a later turn of the same chat has prepared the workspace. Nothing else ends it if
the shells could not be resumed: after a hand-back the control plane has no mark for its replay.

The end of a lease alone ends no suspension, and neither does the death of the turn's process. Its
commands go on without it: Docker unpacks a checkout whose copy has begun, with no process in the
container that would show it, and a ``docker exec`` whose client was killed leaves its command
running. Nothing here can tell when the last of them has stopped. These terminals stay suspended
until the chat's next turn has prepared the workspace, or until the control plane's replay.

One case is left, as before: a turn that gives up on a ``docker exec`` after its time resumes the
terminals as it ends, and the command may go on for a while.

The control plane suspends and resumes the same terminals for the same job, and the registry of
terminals counts per job. Whichever of the two resumes first lets them go on, and the other one then
finds nothing to do.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from cloud_agent_host.session_lifecycle import SessionBusy

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.manager_api.terminal_manager import _TerminalManager
    from cloud_agent_host.supervisor.turn_leases import TurnLeases


@dataclass(frozen=True)
class TurnSuspension:
    """One turn's suspension of the terminals of its group."""

    thread_id: str
    token: str = field(repr=False)
    job_id: str
    #: The origin of the group, by which the registry keeps the terminals of all its members.
    origin: str


class TurnSuspensions:
    """Which turns keep terminals suspended. The steps of one group must run one at a time."""

    def __init__(self, terminals: _TerminalManager) -> None:
        self._terminals = terminals
        self._lock = threading.Lock()
        #: Each suspension, and whether its turn has said that it is done with the workspace.
        self._held: dict[TurnSuspension, bool] = {}
        #: The token of each chat's last turn that has resumed. It suspends nothing again.
        self._resumed: dict[str, str] = {}

    def turn_done(self, thread_id: str, token: str) -> None:
        """Note that a turn has said that it is done with the workspace."""
        with self._lock:
            for turn in self._held:
                if (turn.thread_id, turn.token) == (thread_id, token):
                    self._held[turn] = True

    def left(self, thread_id: str) -> list[TurnSuspension]:
        """What the turns of a chat that are done still keep suspended."""
        with self._lock:
            return [
                turn for turn, done in self._held.items() if done and turn.thread_id == thread_id
            ]

    def suspend(self, turn: TurnSuspension, leases: TurnLeases) -> None:
        """Suspend the group's terminals, unless the request comes too late.

        A turn does not wait for the answer for ever. It may have resumed the terminals since, or
        have ended, and the next turn may suspend them for the same job.
        """
        with self._lock:
            if self._resumed.get(turn.thread_id) == turn.token:
                return
            # Before the lease is looked at, so that the end of the turn finds this suspension. If
            # the turn has ended, the next one's resume drops the note.
            self._held.setdefault(turn, False)
        if leases.holds(turn.thread_id, turn.token):
            self._terminals.suspend(turn.origin, job_id=turn.job_id)

    def resume(self, turn: TurnSuspension, leases: TurnLeases) -> None:
        """End the suspension of a turn that has prepared the workspace, and all older ones."""
        if leases.at_work(turn.thread_id, turn.token):
            raise SessionBusy("the workspace is still being prepared")
        with self._lock:
            self._resumed[turn.thread_id] = turn.token
            older = [held for held in self._held if held.thread_id == turn.thread_id]
        # The turn's own also if only the control plane has suspended for it.
        for ended in {turn, *older}:
            self._end(ended)

    def resume_left(
        self, turn: TurnSuspension, leases: TurnLeases, retry: Callable[[], None]
    ) -> None:
        """End the suspension of a turn that is done, unless its chat is at work now.

        If something holds the workspace, ``retry`` is called when it is released. Somebody who
        takes it meanwhile waits for one shell at most; the others are resumed by the retry.

        A newer turn may count on the same job's suspension. It ends this one with its own.
        """
        with leases.ended(turn.thread_id, turn.token, retry) as go_on:
            if go_on is not None:
                self._end(turn, go_on)

    def _end(self, turn: TurnSuspension, go_on: Callable[[], bool] | None = None) -> None:
        """Resume for the turn, which keeps its suspension if that is not done or not confirmed."""
        if self._terminals.resume(turn.origin, job_id=turn.job_id, go_on=go_on)["ok"]:
            with self._lock:
                self._held.pop(turn, None)
