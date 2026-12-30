"""The attempt lifecycle in Postgres, one mixin per concern."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.storage.repositories.attempt_commands.claims import ClaimsMixin
from cloud_agent.storage.repositories.attempt_commands.lifecycle import LifecycleMixin
from cloud_agent.storage.repositories.attempt_commands.reaper import ReaperMixin
from cloud_agent.storage.repositories.attempt_commands.records import RecordsMixin
from cloud_agent.storage.repositories.attempt_commands.reports import ReportsMixin

if TYPE_CHECKING:
    import asyncpg

    from cloud_agent.ports.change_wakes import ChangeWakes


class PostgresAttemptCommands(ClaimsMixin, LifecycleMixin, RecordsMixin, ReportsMixin, ReaperMixin):
    """Claim, heartbeat, transition and reap -- every fenced write a worker makes.

    Where the lease and its fencing generation live. Every write here is fenced
    or idempotent, because a superseded attempt must not publish anything.
    """

    def __init__(self, pool: asyncpg.Pool, wakes: ChangeWakes) -> None:
        """Wrap the pool the control plane already owns; ``wakes`` hears what committed."""
        self._pool = pool
        self._wakes = wakes
