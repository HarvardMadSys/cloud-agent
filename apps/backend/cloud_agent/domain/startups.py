"""What the reads of startups go by: which part ran a stage, and how one that stands so is stored."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Literal

from cloud_agent.domain.trajectory import stage_standing

if TYPE_CHECKING:
    from cloud_agent.domain.trajectory import StageStanding
    from cloud_agent_shared.trajectory.records import State

#: The part of the service that ran a stage.
type StagePart = Literal["runner", "sandbox_manager"]

#: The runner's stages that call the sandbox manager. What ran inside one is the sandbox manager's.
#: The runner's other stages hold steps of its own.
MANAGER_CALLS: Final = frozenset({"supervisor_acquire", "resident_start"})

#: What an attempt's row may say, by the ``CHECK`` on its status.
ATTEMPT_STATUSES: Final = ("running", "finished", "superseded", "aborted")


class StartupWindowTooWide(Exception):
    """The window has more startups than can be summed up in time."""


def stage_part(within: str | None) -> StagePart:
    """The part that ran a stage inside the runner's stage ``within``, or beside it if None."""
    return "sandbox_manager" if within in MANAGER_CALLS else "runner"


def recorded_as(standing: StageStanding) -> tuple[State, list[str]]:
    """The state that a stage which stands as ``standing`` is stored with, and its attempt's."""
    state: State = "open" if standing == "lost" else standing
    statuses = [status for status in ATTEMPT_STATUSES if stage_standing(state, status) == standing]
    return state, statuses
