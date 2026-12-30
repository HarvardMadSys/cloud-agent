"""The retained-sandbox repository, composed of one mixin per aggregate."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.storage.repositories.sandbox.admin_deletion import AdminDeletionMixin
from cloud_agent.storage.repositories.sandbox.checkpoints import CheckpointMixin
from cloud_agent.storage.repositories.sandbox.lost_restores import LostRestoreMixin
from cloud_agent.storage.repositories.sandbox.members import MemberLifecycleMixin
from cloud_agent.storage.repositories.sandbox.observations import ObservationMixin
from cloud_agent.storage.repositories.sandbox.stops import GroupStopMixin
from cloud_agent.storage.repositories.sandbox.workspace import WorkspaceMixin

if TYPE_CHECKING:
    import asyncpg

    from cloud_agent.ports.change_wakes import ChangeWakes


class PostgresSandboxRepository(
    AdminDeletionMixin,
    LostRestoreMixin,
    GroupStopMixin,
    WorkspaceMixin,
    MemberLifecycleMixin,
    CheckpointMixin,
    ObservationMixin,
):
    """One chat, one restartable sandbox: reserve, admit, settle, abandon.

    Also the fencing a terminal workspace needs. The most stateful surface in the control plane.
    """

    def __init__(self, pool: asyncpg.Pool, wakes: ChangeWakes) -> None:
        """Wrap the pool the control plane already owns; ``wakes`` hears what a commit changed."""
        self._pool = pool
        self._wakes = wakes
