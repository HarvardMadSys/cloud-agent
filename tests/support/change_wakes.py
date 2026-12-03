"""A stand-in for a process's change wakes that records what the store told it.

A store hands what a committed transaction stored to its
:class:`~cloud_agent.ports.change_wakes.ChangeWakes`. Tests of the writers give
it one of these, and assert each writer told it, and only once its change had
committed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

    from cloud_agent.ports.change_wakes import OwnerChange


class RecordedWakes:
    """Every wake a store asked for, in order."""

    def __init__(self) -> None:
        self.job_events: list[str] = []
        self.owner_changes: list[OwnerChange] = []
        self.environment_runs: list[str] = []

    async def committed(
        self,
        *,
        job_events: Iterable[str] = (),
        owner_changes: Iterable[OwnerChange] = (),
        environment_runs: Iterable[str] = (),
    ) -> None:
        self.job_events.extend(job_events)
        self.owner_changes.extend(owner_changes)
        self.environment_runs.extend(environment_runs)

    def clear(self) -> None:
        self.job_events.clear()
        self.owner_changes.clear()
        self.environment_runs.clear()
